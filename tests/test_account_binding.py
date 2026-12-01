"""The panel is bound to one account: per-account data lives in its profile, global data in config.json."""
import json
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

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

    def test_net_proxy_row_shows_ip_port_and_exit_ip_never_the_password(self):
        w = self.window()
        self.assertEqual(w.net_proxy_output.text(), 'No proxy (direct)')  # direct: no automatic network call
        second = w.account_store.create(label='Second')
        w.account_store.update(second['id'], net_proxy='1.2.3.4:80:u:secretpw')
        self.addCleanup(gui.net_proxy.set_active, '')
        with patch.object(gui.net_proxy, 'check_exit_ip', return_value='9.9.9.9') as check:
            self.assertTrue(self.switch(w, second['id']))
            deadline = time.monotonic() + 5
            while 'checking' in w.net_proxy_output.text() and time.monotonic() < deadline:
                QApplication.processEvents()
                time.sleep(0.01)
        check.assert_called_once_with('1.2.3.4:80:u:secretpw')
        self.assertEqual(w.net_proxy_output.text(), '1.2.3.4:80 → exit IP 9.9.9.9')
        self.assertNotIn('secretpw', w.net_proxy_output.text())
        with patch.object(gui.net_proxy, 'check_exit_ip') as again:
            w.refresh_net_proxy_status()  # same proxy (cookie reload): no new check
        again.assert_not_called()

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

    def switch_counting_info(self, window, account_id, info):
        """Switch with the real refresh_account_info decision, answering any fetch with `info`."""
        def answered_fetch(**_):
            window.account_info_in_flight = True  # what the real refresh sets before its worker answers
            window.on_account_info_loaded((window._account_request_id, info))
        with patch.object(window, 'check_cookies'), patch.object(window, 'ensure_device_identifiers'), \
             patch.object(window, 'get_cookie_file_status', return_value=(True, 'ok')), \
             patch.object(window, 'refresh_account_info', side_effect=answered_fetch) as fetch:
            self.assertTrue(window.switch_account(account_id))
        return fetch.call_count

    def test_switching_back_reuses_recent_account_info(self):  # spec 003 D8/D9/D11
        w = self.window()
        first_id, second = w.account_id, w.account_store.create(label='Second')
        info_a = {'account': {'username': 'alice', 'user_id_str': '1'}, 'status': 'Ready', 'can_go_live': True}
        info_b = {'account': {'username': 'bob', 'user_id_str': '2'}, 'status': 'Restricted'}
        clock = [1000.0]
        with patch.object(gui.time, 'monotonic', side_effect=lambda: clock[0]):
            w.account_info_in_flight = True
            w.on_account_info_loaded((w._account_request_id, info_a))  # first account loaded once
            self.assertEqual(self.switch_counting_info(w, second['id'], info_b), 1)
            self.assertEqual(self.switch_counting_info(w, first_id, info_a), 0)  # from cache
            self.assertEqual((w.account_username.text(), w.account_status.text()), ('alice', 'Ready'))
            self.assertTrue(w.account_can_go_live)
            clock[0] += 601
            self.assertEqual(self.switch_counting_info(w, second['id'], info_b), 1)  # expired
            w.on_agent_state_changed(first_id, {})  # went live / ended: eligibility may have changed
            self.assertEqual(self.switch_counting_info(w, first_id, info_a), 1)
            w.handle_account_info_error('')  # a failed load forgets the entry
            self.assertEqual(self.switch_counting_info(w, second['id'], info_b), 0)
            self.assertEqual(self.switch_counting_info(w, first_id, info_a), 1)
            w.device_type_combo.setCurrentIndex(1)  # other client mode: separate entry
            with patch.object(w, 'refresh_account_info'):
                self.switch(w, second['id'])
            self.assertEqual(self.switch_counting_info(w, first_id, info_a), 1)
            w.reload_current_account(cookies_updated=(second['id'],))  # cookies replaced in Manage accounts
            self.assertEqual(self.switch_counting_info(w, second['id'], info_b), 1)

    def test_switching_back_restores_recent_violation_details_without_alerting(self):  # spec 003 D10
        w = self.window()
        first_id, second = w.account_id, w.account_store.create()
        safety = {'status': 'Warning', 'active_violation_ids': ['v1'], 'active_violation_count': 1,
                  'active_violation_summaries': ['Fixture violation']}
        clock = [1000.0]
        w.app_in_focus = True
        with patch.object(gui.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(w, 'get_cookie_file_status', return_value=(True, 'ok')), \
             patch.object(w, 'refresh_audience_safety') as fetch, \
             patch.object(w, 'new_violation_detected') as alert:
            w.apply_audience_safety({'audience': {}, 'safety': safety, 'account_id': first_id})
            alert.emit.assert_called_once()
            self.switch(w, second['id'])
            self.assertIsNone(w._safety_fetched_at)
            clock[0] += 120
            QTest.qWait(30)
            fetch.reset_mock()
            self.switch(w, first_id)
            QTest.qWait(30)  # a scheduled immediate check would fire here
            self.assertEqual(w._safety_fetched_at, 1000.0)
            self.assertEqual(w.active_violation_ids, {'v1'})
            self.assertEqual(w.violation_status_output.text(), 'Warning')
            alert.emit.assert_called_once()  # no second popup for details already seen
            fetch.assert_not_called()
            self.switch(w, second['id'])
            clock[0] += 300  # older than the idle check interval: not restored
            self.switch(w, first_id)
            self.assertIsNone(w._safety_fetched_at)
            self.assertEqual(w.active_violation_ids, set())

    def test_violation_restore_survives_leaving_a_live_account_and_live_target_shows_agent_status(self):
        w = self.window()
        first_id, second = w.account_id, w.account_store.create()
        agent = AgentStub(w)
        w.apply_agent_snapshot(agent.set_state('live'))  # the first account streams in its agent
        clock = [1000.0]
        w.app_in_focus = True
        with patch.object(gui.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(w, 'get_cookie_file_status', return_value=(True, 'ok')), \
             patch.object(w, 'refresh_audience_safety') as fetch:
            w.apply_audience_safety({'audience': {}, 'safety': {'status': 'OK', 'active_violation_count': 0},
                                     'account_id': first_id})
            w.on_agent_event(first_id, 'safety', {'status': 'Warning', 'active_violation_count': 2})
            self.switch(w, second['id'])
            w.apply_audience_safety({'audience': {}, 'safety': {'status': 'Idle check', 'active_violation_ids': ['v2'],
                                                                'active_violation_count': 1}, 'account_id': second['id']})
            self.switch(w, first_id)
            self.assertTrue(w.is_live)
            self.assertIn('Warning (2 active)', w.violation_status_output.text())  # agent wins over the cache
            QTest.qWait(30)
            fetch.reset_mock()
            self.switch(w, second['id'])  # leaving the live account must not wipe the restore
            QTest.qWait(30)
            self.assertFalse(w.is_live)
            self.assertEqual(w.violation_status_output.text(), 'Idle check')
            self.assertEqual(w._safety_fetched_at, 1000.0)
            fetch.assert_not_called()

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
