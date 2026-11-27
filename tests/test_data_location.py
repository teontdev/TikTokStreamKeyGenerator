"""Data folder relocation: copy_data_dir, the Data page flow and the start-up check (spec 001 T11)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from Libs import app_paths, data_location_ui as ui
from Libs.accounts import AccountStore, AccountStoreError, copy_data_dir
from Libs.fluent_ui import AccentMessageBox

app = QApplication.instance() or QApplication([])


def tree(root):
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob('*') if p.is_file())


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.src, self.dst, self.home = self.temp / 'src', self.temp / 'dst', self.temp / 'home'
        for folder in (self.src, self.dst, self.home):
            folder.mkdir()

    def populate(self):
        store = AccountStore(str(self.src))
        first = store.create(label='One')
        second = store.create(label='Two')
        store.save_profile(first['id'], {'title': 'hello'})
        (self.src / 'config.json').write_text(json.dumps({'telegram_chat_id': '1'}))
        (self.src / 'campaign_views.json').write_text('{}')
        (Path(store.account_dir(first['id'])) / 'cookies.json').write_text('[{"name":"a","value":"b"}]')
        (self.src / 'accounts' / '_staging').mkdir()
        (self.src / 'accounts' / '_staging' / 'junk.json').write_text('{}')
        outside = self.src / 'old_cookies.json'
        outside.write_text('[{"name":"c","value":"d"}]')
        store.update(second['id'], cookies_path='old_cookies.json')
        return store, first, second


class CopyTests(Base):
    def test_copies_everything_and_pulls_outside_cookies_into_the_account_folder(self):
        store, first, second = self.populate()
        before = {name: (self.src / name).read_bytes() for name in tree(self.src)}
        copy_data_dir(str(self.src), str(self.dst))
        self.assertEqual({name: (self.src / name).read_bytes() for name in tree(self.src)}, before)
        files = tree(self.dst)
        for name in ('config.json', 'accounts.json', 'campaign_views.json',
                     f'accounts/{first["id"]}/profile.json', f'accounts/{first["id"]}/cookies.json',
                     f'accounts/{second["id"]}/cookies.json'):
            self.assertIn(name.replace('/', os.sep), files)
        self.assertFalse([name for name in files if '_staging' in name])
        copied = AccountStore(str(self.dst)).get(second['id'])
        self.assertEqual(copied['cookies_path'], f'accounts/{second["id"]}/cookies.json')
        self.assertTrue(os.path.isfile(AccountStore(str(self.dst)).cookies_path(copied)))
        self.assertEqual(store.get(second['id'])['cookies_path'], 'old_cookies.json')

    def test_destination_with_data_is_refused_and_untouched(self):
        self.populate()
        (self.dst / 'config.json').write_text('{"keep": true}')
        with self.assertRaisesRegex(AccountStoreError, 'config.json'):
            copy_data_dir(str(self.src), str(self.dst))
        self.assertEqual(tree(self.dst), ['config.json'])
        self.assertEqual(json.loads((self.dst / 'config.json').read_text()), {'keep': True})

    def test_existing_accounts_or_campaign_views_in_the_destination_are_never_overwritten(self):
        self.populate()
        (self.dst / 'accounts' / 'x').mkdir(parents=True)
        (self.dst / 'accounts' / 'x' / 'cookies.json').write_text('[]')
        with self.assertRaisesRegex(AccountStoreError, 'accounts'):
            copy_data_dir(str(self.src), str(self.dst))
        self.assertEqual(tree(self.dst), [os.path.join('accounts', 'x', 'cookies.json')])
        (self.dst / 'accounts' / 'x' / 'cookies.json').unlink()
        (self.dst / 'campaign_views.json').write_text('{"keep": 1}')
        with self.assertRaisesRegex(AccountStoreError, 'campaign_views.json'):
            copy_data_dir(str(self.src), str(self.dst))
        self.assertEqual((self.dst / 'campaign_views.json').read_text(), '{"keep": 1}')

    def test_unrelated_json_files_in_the_destination_are_not_read(self):
        self.populate()
        (self.dst / 'tsconfig.json').write_text('{ // comment }')
        copy_data_dir(str(self.src), str(self.dst))
        self.assertIn('accounts.json', tree(self.dst))

    def test_absolute_cookies_path_inside_the_old_folder_becomes_relative(self):
        store, first, _ = self.populate()
        store.update(first['id'], cookies_path=str(self.src / 'accounts' / first['id'] / 'cookies.json'))
        copy_data_dir(str(self.src), str(self.dst))
        self.assertEqual(AccountStore(str(self.dst)).get(first['id'])['cookies_path'],
                         f'accounts/{first["id"]}/cookies.json')

    def test_a_broken_json_aborts_and_removes_what_was_copied(self):
        _, first, _ = self.populate()
        (self.src / 'accounts' / first['id'] / 'profile.json').write_text('{broken')
        with self.assertRaisesRegex(AccountStoreError, 'read back'):
            copy_data_dir(str(self.src), str(self.dst))
        self.assertEqual(tree(self.dst), [])
        self.assertIn('config.json', tree(self.src))


class PageTests(Base):
    def setUp(self):
        super().setUp()
        patcher = patch.object(app_paths, 'app_home_dir', return_value=str(self.home))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.window = Mock(account_id='abc', settings_dialog=None)
        self.window.agent_hub.any_running.return_value = False
        app_paths.set_configured_data_dir(str(self.src))
        self.populate()
        self.page = ui.DataLocationPage(self.window)

    def test_change_is_refused_while_an_agent_runs(self):
        self.window.agent_hub.any_running.return_value = True
        self.assertFalse(self.page.switch_to(str(self.dst)))
        self.window.show_error.assert_called_once()
        self.assertIn('Stop all background streams', self.window.show_error.call_args.args[0])
        self.assertEqual(tree(self.dst), [])
        self.assertEqual(app_paths.configured_data_dir(), str(self.src))

    def test_change_copies_writes_the_pointer_and_restarts_on_the_same_account(self):
        self.assertTrue(self.page.switch_to(str(self.dst)))
        self.window.save_config.assert_called_once_with(show_message=False)
        self.assertIn('accounts.json', tree(self.dst))
        self.assertEqual(app_paths.configured_data_dir(), str(self.dst))
        self.window.restart_panel.assert_called_once_with('abc')

    def test_copy_failure_changes_nothing(self):
        (self.dst / 'accounts.json').write_text('{}')
        with patch.object(ui.QMessageBox, 'question', return_value=ui.QMessageBox.No):
            self.assertFalse(self.page.switch_to(str(self.dst)))
        self.assertEqual(app_paths.configured_data_dir(), str(self.src))
        self.window.restart_panel.assert_not_called()
        with patch.object(ui, 'copy_data_dir', side_effect=AccountStoreError('disk full')):
            (self.dst / 'accounts.json').unlink()
            self.assertFalse(self.page.switch_to(str(self.dst)))
        self.window.show_error.assert_called_once()
        self.assertEqual(app_paths.configured_data_dir(), str(self.src))
        self.window.restart_panel.assert_not_called()

    def test_existing_data_in_the_target_is_used_without_copying(self):
        (self.dst / 'accounts.json').write_text('{"version":1,"accounts":[]}')
        with patch.object(ui.QMessageBox, 'question', return_value=ui.QMessageBox.Yes), \
                patch.object(ui, 'copy_data_dir') as copy:
            self.assertTrue(self.page.switch_to(str(self.dst)))
        copy.assert_not_called()
        self.assertEqual(app_paths.configured_data_dir(), str(self.dst))
        self.window.restart_panel.assert_called_once()

    def test_unusable_existing_data_is_refused_before_the_pointer_changes(self):
        (self.dst / 'accounts.json').write_text('{broken')
        with patch.object(ui.QMessageBox, 'question', return_value=ui.QMessageBox.Yes):
            self.assertFalse(self.page.switch_to(str(self.dst)))
        self.window.show_error.assert_called_once()
        self.assertEqual(app_paths.configured_data_dir(), str(self.src))
        self.window.restart_panel.assert_not_called()

    def test_same_folder_is_ignored(self):
        self.assertFalse(self.page.switch_to(str(self.src)))
        self.window.restart_panel.assert_not_called()

    def test_reset_removes_the_pointer_and_returns_to_the_default_folder(self):
        (self.home / 'config.json').write_text('{}')
        with patch.object(ui.QMessageBox, 'question', return_value=ui.QMessageBox.Yes):
            self.page.reset()
        self.assertIsNone(app_paths.configured_data_dir())
        self.assertEqual(app_paths.user_data_dir(), str(self.home))
        self.window.restart_panel.assert_called_once_with('abc')


class StartupTests(Base):
    def setUp(self):
        super().setUp()
        patcher = patch.object(app_paths, 'app_home_dir', return_value=str(self.home))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_unavailable_folder_loops_until_a_usable_one_is_chosen(self):
        app_paths.set_configured_data_dir(str(self.temp / 'missing'))
        with patch.object(ui, '_ask_startup_choice', side_effect=[ui.RETRY, ui.DEFAULT]) as ask:
            self.assertTrue(ui.ensure_data_dir_available())
        self.assertEqual(ask.call_count, 2)
        self.assertIsNone(app_paths.configured_data_dir())

    def test_choose_another_folder_only_moves_the_pointer(self):
        app_paths.set_configured_data_dir(str(self.temp / 'missing'))
        with patch.object(ui, '_ask_startup_choice', side_effect=[ui.CHOOSE]), \
                patch.object(ui.QFileDialog, 'getExistingDirectory', return_value=str(self.dst)):
            self.assertTrue(ui.ensure_data_dir_available())
        self.assertEqual(app_paths.configured_data_dir(), str(self.dst))
        self.assertEqual(tree(self.dst), [])

    def test_unwritable_pointer_is_reported_and_the_question_repeats(self):
        app_paths.set_configured_data_dir(str(self.temp / 'missing'))
        with patch.object(ui, '_ask_startup_choice', side_effect=[ui.DEFAULT, ui.EXIT]),                 patch.object(app_paths, 'set_configured_data_dir', side_effect=OSError('locked')),                 patch.object(ui.QMessageBox, 'critical') as critical:
            self.assertFalse(ui.ensure_data_dir_available())
        critical.assert_called_once()

    def test_exit_stops_start_up_and_keeps_the_pointer(self):
        missing = str(self.temp / 'missing')
        app_paths.set_configured_data_dir(missing)
        with patch.object(ui, '_ask_startup_choice', side_effect=[ui.EXIT]):
            self.assertFalse(ui.ensure_data_dir_available())
        self.assertEqual(app_paths.configured_data_dir(), missing)

    def test_available_folder_does_not_ask(self):
        with patch.object(ui, '_ask_startup_choice') as ask:
            self.assertTrue(ui.ensure_data_dir_available())
        ask.assert_not_called()


class PanelPathTests(unittest.TestCase):
    def test_refresh_data_paths_follows_the_pointer(self):
        from tests import test_client_modes as base_modes
        gui = base_modes.gui
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp) / 'data'
            data.mkdir()
            old = gui.CONFIG_PATH, gui.DEFAULT_COOKIES_PATH
            self.addCleanup(lambda: setattr(gui, 'CONFIG_PATH', old[0]) or setattr(gui, 'DEFAULT_COOKIES_PATH', old[1]))
            with patch.object(app_paths, 'app_home_dir', return_value=str(Path(temp) / 'home')):
                app_paths.set_configured_data_dir(str(data))
                gui._refresh_data_paths()
            self.assertEqual(gui.CONFIG_PATH, str(data / 'config.json'))
            self.assertEqual(gui.DEFAULT_COOKIES_PATH, str(data / 'cookies.json'))

    def test_restart_closes_the_server_and_releases_the_lock_before_starting_the_new_panel(self):
        from tests import test_client_modes as base_modes
        gui = base_modes.gui
        order = []
        window = Mock(spec=['_panel_server', '_panel_lock', 'agent_hub', 'show_error'])
        window._panel_server.close.side_effect = lambda: order.append('server')
        window._panel_lock.release.side_effect = lambda: order.append('lock')
        with patch.object(gui, 'start_new_panel', side_effect=lambda account: order.append(f'start {account}') or True), \
                patch.object(gui.QApplication, 'quit', side_effect=lambda: order.append('quit')):
            gui.StreamKeyGeneratorWindow.restart_panel(window, 'abc')
        self.assertEqual(order, ['server', 'lock', 'start abc', 'quit'])
        self.assertTrue(window._restarting)
        window.show_error.assert_not_called()
        with patch.object(gui, 'start_new_panel', return_value=False), patch.object(gui.QApplication, 'quit'):
            gui.StreamKeyGeneratorWindow.restart_panel(window, 'abc')
        window.show_error.assert_called_once()


if __name__ == '__main__':
    unittest.main()
