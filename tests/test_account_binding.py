"""The panel is bound to one account: per-account data lives in its profile, global data in config.json."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import test_client_modes as base
from tests.gui_helpers import AgentStub

gui = base.gui


class AccountBindingTests(unittest.TestCase):
    setUpClass = classmethod(base.ModeTests.setUpClass.__func__)
    setUp = base.ModeTests.setUp
    window = base.ModeTests.window
    saved_profile = base.ModeTests.saved_profile

    def registry(self):
        return json.loads((Path(self.temp.name) / 'accounts.json').read_text())['accounts']

    def config_file(self):
        return json.loads(Path(self.path).read_text())

    def switch(self, window, account_id):
        with patch.object(window, 'refresh_account_info'), patch.object(window, 'check_cookies'),              patch.object(window, 'ensure_device_identifiers') as devices:
            result = window.switch_account(account_id)
        self.devices_ensured = devices.called
        return result

    def test_legacy_config_opens_with_old_cookies_and_device(self):
        w = self.window()
        accounts = self.registry()
        self.assertEqual(len(accounts), 1)
        self.assertEqual(w.account_id, accounts[0]['id'])
        self.assertEqual(Path(w.cookie_file_path), Path(self.cookies))
        self.assertEqual((w.device_id, w.install_id), ('111', '222'))
        self.assertIn(accounts[0]['label'], w.windowTitle())

    def test_save_config_splits_profile_and_global_keys(self):
        w = self.window()
        w.save_config(False)
        profile, config = self.saved_profile(), self.config_file()
        self.assertIn('devices', profile)
        # Legacy keys already in config.json stay untouched; new per-account data never lands there.
        self.assertEqual(config['cookies_path'], self.cookies)
        self.assertEqual(config['device_id'], '111')
        self.assertNotIn('devices', config)
        self.assertEqual(config['custom_future_option'], 'preserve')
        self.assertTrue(config['suppress_donation_reminder'])
        self.assertEqual(config['last_account_id'], w.account_id)
        self.assertNotIn('rapidapi_key', profile)

    def test_second_account_does_not_inherit_legacy_device_id(self):
        w = self.window()
        second = w.account_store.create(label='Second')
        self.assertTrue(self.switch(w, second['id']))
        self.assertEqual(w.account_id, second['id'])
        self.assertEqual((w.device_id, w.install_id), ('', ''))
        self.assertIn('Second', w.windowTitle())
        self.assertEqual(Path(w.cookie_file_path), Path(w.account_store.cookies_path(second)))
        # The first account kept its identity.
        self.assertEqual(self.saved_profile(0)['devices']['pc']['device_id'], '111')
        self.assertTrue(self.switch(w, self.registry()[0]['id']))
        self.assertEqual((w.device_id, w.install_id), ('111', '222'))

    def test_switch_is_allowed_while_live_in_the_background_and_refused_while_busy(self):
        w = self.window()
        second = w.account_store.create()
        first_id = w.account_id
        agent = AgentStub(w)
        w.apply_agent_snapshot(agent.set_state('live'))
        self.assertTrue(w.is_live)
        self.assertTrue(self.switch(w, second['id']))  # the first account keeps streaming in its agent
        self.assertEqual(w.account_id, second['id'])
        self.assertFalse(w.is_live)
        self.assertTrue(self.switch(w, first_id))
        self.assertTrue(w.is_live)
        self.assertEqual(w.current_room_id, '100')
        w._foreground_task = object()
        self.assertFalse(self.switch(w, second['id']))
        self.assertEqual(w.account_id, first_id)
        w._foreground_task = None

    def test_switch_to_unknown_account_is_refused(self):
        w = self.window()
        self.assertFalse(self.switch(w, 'missing'))

    def test_account_info_updates_label_and_warns_once_about_duplicate_user(self):
        w = self.window()
        other = w.account_store.create(label='Other', user_id='42')
        info = {'account': {'username': 'alice', 'user_id_str': '42'}}
        with patch.object(w, 'show_info') as notice:
            w.apply_account_info(info)
            w.apply_account_info({'account': {'username': 'alice2', 'user_id_str': '42'}})
        stored = w.account_store.get(w.account_id)
        self.assertEqual((stored['label'], stored['user_id']), ('@alice2', '42'))
        self.assertIn('@alice2', w.windowTitle())
        notice.assert_called_once()
        self.assertNotEqual(other['id'], w.account_id)

    def test_switch_resets_device_setup_and_registers_new_account(self):
        w = self.window()
        second = w.account_store.create()
        w.device_initialization_attempted = True
        w.device_initialization_errors = {'pc': 'old failure'}
        self.assertTrue(self.switch(w, second['id']))
        self.assertFalse(w.device_initialization_attempted)
        self.assertEqual(w.device_initialization_errors, {})
        self.assertTrue(self.devices_ensured)

    def test_switch_is_refused_while_device_setup_or_proxy_is_running(self):
        w = self.window()
        second = w.account_store.create()
        for attribute in ('device_initialization_in_flight', 'local_proxy_starting'):
            setattr(w, attribute, True)
            self.assertFalse(self.switch(w, second['id']), attribute)
            setattr(w, attribute, False)

    def test_switch_clears_previous_account_safety_data_and_ignores_stale_results(self):
        w = self.window()
        second = w.account_store.create()
        w.active_violation_ids = {'v1'}
        self.assertTrue(self.switch(w, second['id']))
        self.assertEqual(w.active_violation_ids, set())
        stale = {'audience': {}, 'safety': {'active_violation_ids': ['v9'], 'active_violation_count': 1},
                 'account_id': 'someone-else'}
        with patch.object(w, 'new_violation_detected') as alert:
            w.apply_audience_safety(stale)
        alert.emit.assert_not_called()
        self.assertEqual(w.active_violation_ids, set())

    def test_new_account_does_not_inherit_game_from_config(self):
        self.config['game_tag_id'] = '77'
        Path(self.path).write_text(json.dumps(self.config))
        w = self.window()
        second = w.account_store.create()
        self.assertTrue(self.switch(w, second['id']))
        self.assertEqual(w.get_selected_game_id() or str(w._config_extra.get('game_tag_id') or ''), '')

    def test_save_config_keeps_config_when_it_cannot_be_read(self):
        w = self.window()
        before = Path(self.path).read_bytes()
        real_open = open

        def locked(path, *args, **kwargs):
            if Path(str(path)) == Path(self.path):
                raise PermissionError('locked by antivirus')
            return real_open(path, *args, **kwargs)

        with patch('builtins.open', locked), patch.object(w, 'show_error') as error:
            w.save_config(True)
        error.assert_called_once()
        self.assertEqual(Path(self.path).read_bytes(), before)

    def test_browse_cookies_validates_confirms_and_copies_into_account_folder(self):
        w = self.window()
        source = Path(self.temp.name) / 'new.json'
        source.write_text(json.dumps([{'name': 'sessionid', 'value': 'x'}]))
        destination = Path(w.account_store.account_dir(w.account_id)) / 'cookies.json'
        picker = patch.object(gui.QFileDialog, 'getOpenFileName', return_value=(str(source), ''))
        with picker, patch.object(w, 'get_cookie_file_status', return_value=(True, 'ok')),              patch.object(gui.QMessageBox, 'question', return_value=gui.QMessageBox.No) as ask,              patch.object(w, 'set_cookies_path') as load:
            w.browse_cookies_file()
        ask.assert_called_once()
        load.assert_not_called()
        self.assertFalse(destination.exists())
        with picker, patch.object(w, 'get_cookie_file_status', return_value=(False, 'none')),              patch.object(w, 'set_cookies_path') as load, patch.object(w, 'refresh_account_info'):
            w.browse_cookies_file()
        load.assert_called_once_with(str(destination), save=True, refresh=True)
        self.assertEqual(destination.read_text(), source.read_text())
        bad = Path(self.temp.name) / 'bad.json'
        bad.write_text('{"nope": 1}')
        with patch.object(gui.QFileDialog, 'getOpenFileName', return_value=(str(bad), '')),              patch.object(w, 'show_error') as error, patch.object(w, 'set_cookies_path') as load:
            w.browse_cookies_file()
        error.assert_called_once()
        load.assert_not_called()

    def test_duplicate_user_warning_repeats_each_session_even_when_registry_matches(self):
        w = self.window()
        w.account_store.create(label='Other', user_id='42')
        w.account_store.update(w.account_id, username='alice', user_id='42')
        w.account = w.account_store.get(w.account_id)
        with patch.object(w, 'show_info') as notice:
            w.apply_account_info({'account': {'username': 'alice', 'user_id_str': '42'}})
        notice.assert_called_once()

    def test_requested_account_id_is_used_when_it_exists(self):
        first = self.window()
        second = first.account_store.create(label='Second')
        with patch.object(gui.StreamKeyGeneratorWindow, 'ensure_device_identifiers', return_value=True), \
             patch.object(gui.StreamKeyGeneratorWindow, 'get_cookie_file_status', return_value=(False, 'No cookies')):
            other = gui.StreamKeyGeneratorWindow(second['id'])
        self.addCleanup(other.close)
        self.assertEqual(other.account_id, second['id'])


if __name__ == '__main__':
    unittest.main()
