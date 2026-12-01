import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from Libs import account_manager_ui as ui
from Libs.accounts import AccountLock, AccountStore
from tests import test_client_modes as base

gui = base.gui
COOKIES = [{'name': 'sessionid', 'value': 'abc'}]


class ManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.lock_dir = os.path.join(self.root, 'locks')
        self.store = AccountStore(self.root)
        self.first = self.store.create(label='First')
        self.used = []
        self.use_result = True

    def dialog(self, current=None):
        dialog = ui.AccountManagerDialog(self.store, current or self.first['id'], self.lock_dir,
                                         lambda account_id: self.used.append(account_id) or self.use_result)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def cookie_file(self, name='src.json', data=COOKIES):
        path = Path(self.root) / name
        path.write_text(json.dumps(data))
        return str(path)

    def select(self, dialog, account_id):
        dialog.table.selectRow(dialog._rows.index(account_id))

    def test_add_from_file_creates_account_and_row(self):
        dialog = self.dialog()
        with patch.object(ui.QFileDialog, 'getOpenFileName', return_value=(self.cookie_file(), '')):
            dialog.add_from_file()
        self.assertEqual(dialog.table.rowCount(), 2)
        added = self.store.load()[1]
        self.assertTrue(os.path.isfile(self.store.cookies_path(added)))
        self.assertEqual(dialog.table.item(1, 2).text(), 'OK')
        self.assertEqual(dialog.selected_id(), added['id'])

    def test_add_from_invalid_file_reports_error_and_adds_nothing(self):
        dialog = self.dialog()
        with patch.object(ui.QFileDialog, 'getOpenFileName', return_value=(self.cookie_file(data={'x': 1}), '')), \
             patch.object(ui.QMessageBox, 'critical') as error:
            dialog.add_from_file()
        error.assert_called_once()
        self.assertEqual(len(self.store.load()), 1)

    def test_empty_account_has_missing_cookies(self):
        dialog = self.dialog()
        dialog.add_empty()
        self.assertEqual(dialog.table.item(1, 2).text(), 'Missing')

    def test_rename_updates_label(self):
        dialog = self.dialog()
        with patch.object(ui.QInputDialog, 'getText', return_value=('  Renamed ', True)):
            dialog.rename()
        self.assertEqual(self.store.get(self.first['id'])['label'], 'Renamed')

    def test_buttons_are_not_clipped_at_default_size(self):
        dialog = self.dialog()
        dialog.show()
        self.addCleanup(dialog.close)
        QApplication.processEvents()
        for button in dialog.findChildren(QPushButton):
            if button.isVisible():
                self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())

    def test_proxy_column_shows_only_ip_port(self):
        self.store.update(self.first['id'], net_proxy='1.2.3.4:80:user:secretpw')
        dialog = self.dialog()
        self.assertEqual(dialog.table.item(0, 4).text(), '1.2.3.4:80')

    def test_set_proxy_saves_valid_and_rejects_invalid(self):
        dialog = self.dialog()
        with patch.object(ui.QInputDialog, 'getText', return_value=('1.2.3.4:80:u:secretpw', True)):
            dialog.set_proxy()
        self.assertEqual(self.store.get(self.first['id'])['net_proxy'], '1.2.3.4:80:u:secretpw')
        with patch.object(ui.QInputDialog, 'getText', return_value=('1.2.3.4:99999:u:secretpw', True)), \
             patch.object(ui.QMessageBox, 'critical') as error:
            dialog.set_proxy()
        error.assert_called_once()
        self.assertNotIn('secretpw', str(error.call_args))
        self.assertEqual(self.store.get(self.first['id'])['net_proxy'], '1.2.3.4:80:u:secretpw')

    def test_proxy_dialog_masks_the_stored_value(self):
        self.store.update(self.first['id'], net_proxy='1.2.3.4:80:u:secretpw')
        dialog = self.dialog()
        with patch.object(ui.QInputDialog, 'getText', return_value=('', False)) as ask:
            dialog.set_proxy()
        self.assertEqual(ask.call_args.kwargs['echo'], ui.QLineEdit.EchoMode.Password)

    def test_clearing_proxy_asks_and_keeps_it_unless_confirmed(self):
        self.store.update(self.first['id'], net_proxy='1.2.3.4:80:u:secretpw')
        dialog = self.dialog()
        with patch.object(ui.QInputDialog, 'getText', return_value=('  ', True)), \
             patch.object(ui.QMessageBox, 'question', return_value=ui.QMessageBox.No) as ask:
            dialog.set_proxy()
        ask.assert_called_once()
        self.assertNotIn('secretpw', str(ask.call_args))
        self.assertEqual(self.store.get(self.first['id'])['net_proxy'], '1.2.3.4:80:u:secretpw')
        with patch.object(ui.QInputDialog, 'getText', return_value=('', True)), \
             patch.object(ui.QMessageBox, 'question', return_value=ui.QMessageBox.Yes):
            dialog.set_proxy()
        self.assertEqual(self.store.get(self.first['id'])['net_proxy'], '')

    def test_agent_started_during_confirmation_keeps_proxy(self):
        self.store.update(self.first['id'], net_proxy='1.2.3.4:80:u:secretpw')
        dialog = self.dialog()
        running = {'now': False}

        def confirm(*_args, **_kwargs):
            running['now'] = True
            return ui.QMessageBox.Yes

        with patch.object(dialog, 'is_running', side_effect=lambda _id: running['now']), \
             patch.object(ui.QInputDialog, 'getText', return_value=('', True)), \
             patch.object(ui.QMessageBox, 'question', side_effect=confirm):
            dialog.set_proxy()
        self.assertEqual(self.store.get(self.first['id'])['net_proxy'], '1.2.3.4:80:u:secretpw')

    def test_empty_input_without_a_proxy_does_not_ask(self):
        dialog = self.dialog()
        with patch.object(ui.QInputDialog, 'getText', return_value=('', True)), \
             patch.object(ui.QMessageBox, 'question') as ask:
            dialog.set_proxy()
        ask.assert_not_called()

    def test_running_account_cannot_edit_proxy_but_can_check_ip(self):
        dialog = self.dialog()
        with patch.object(dialog, 'is_running', return_value=True):
            dialog.update_buttons()
        self.assertFalse(dialog.proxy_button.isEnabled())
        self.assertTrue(dialog.check_ip_button.isEnabled())

    def test_stalled_check_ip_never_blocks_closing(self):  # a trickling proxy can hold the check for ever
        dialog = self.dialog()
        dialog.checking = True
        with patch.object(type(dialog).__mro__[1], 'reject') as close:
            dialog.reject()
        close.assert_called_once()

    def wait_check(self, dialog):
        import time
        deadline = time.monotonic() + 5
        while dialog.checking and time.monotonic() < deadline:
            self.app.processEvents()
        self.assertFalse(dialog.checking)

    def test_check_ip_reports_ip_and_errors_without_password(self):
        self.store.update(self.first['id'], net_proxy='1.2.3.4:80:u:secretpw')
        dialog = self.dialog()
        with patch.object(ui.net_proxy, 'check_exit_ip', return_value='9.9.9.9'):
            dialog.check_ip()
            self.wait_check(dialog)
        self.assertIn('9.9.9.9', dialog.status_label.text())
        self.assertNotIn('secretpw', dialog.status_label.text())
        with patch.object(ui.net_proxy, 'check_exit_ip', side_effect=RuntimeError('Proxy connection failed (ProxyError)')):
            dialog.check_ip()
            self.wait_check(dialog)
        self.assertIn('IP check failed', dialog.status_label.text())
        self.assertNotIn('secretpw', dialog.status_label.text())

    def test_remove_moves_folder_to_removed_after_confirmation(self):
        other = self.store.create(label='Other', cookies_source=self.cookie_file())
        dialog = self.dialog()
        self.select(dialog, other['id'])
        with patch.object(ui.QMessageBox, 'question', return_value=ui.QMessageBox.No):
            dialog.remove()
        self.assertEqual(len(self.store.load()), 2)
        with patch.object(ui.QMessageBox, 'question', return_value=ui.QMessageBox.Yes) as ask:
            dialog.remove()
        self.assertIn('accounts/_removed', ask.call_args.args[2])
        self.assertEqual([a['id'] for a in self.store.load()], [self.first['id']])
        self.assertEqual(len(os.listdir(os.path.join(self.root, 'accounts', '_removed'))), 1)

    def test_selected_and_running_accounts_cannot_be_removed(self):
        other = self.store.create(label='Other')
        dialog = self.dialog()
        with patch.object(ui.QMessageBox, 'warning') as warn, patch.object(ui.QMessageBox, 'question') as ask:
            self.select(dialog, self.first['id'])
            dialog.remove()
            lock = AccountLock(self.lock_dir, other['id'])
            self.assertTrue(lock.acquire())
            self.addCleanup(lock.release)
            dialog.refresh(select=other['id'])
            self.assertEqual(dialog.table.item(1, 3).text(), 'Running')
            dialog.remove()
        self.assertEqual(warn.call_count, 2)
        ask.assert_not_called()
        self.assertEqual(len(self.store.load()), 2)

    def test_use_calls_back_and_closes_only_when_accepted(self):
        other = self.store.create(label='Other')
        dialog = self.dialog()
        self.select(dialog, other['id'])
        self.use_result = False
        with patch.object(ui.QMessageBox, 'information') as notice:
            dialog.use()
        notice.assert_called_once()
        self.assertEqual(dialog.current_account_id, self.first['id'])
        self.use_result = True
        dialog.use()
        self.assertEqual(self.used, [other['id'], other['id']])
        self.assertEqual(dialog.current_account_id, other['id'])
        self.assertEqual(dialog.result(), QDialog.Accepted)

    def studio_account(self, user_id, username):
        return SimpleNamespace(user_id=user_id, username=username, nickname='N', current=False, filename='x.json')

    def run_studio_import(self, dialog, studio_account, saved_path):
        fake = SimpleNamespace(exec=lambda: QDialog.Accepted, saved_path=saved_path,
                               selected_account=lambda: studio_account)
        with patch.object(ui, 'StudioImportDialog', return_value=fake) as factory:
            dialog._on_studio_accounts([studio_account])
        return factory

    def test_studio_import_new_user_creates_account_and_cleans_staging(self):
        dialog = self.dialog()
        saved = self.cookie_file('studio.json')
        factory = self.run_studio_import(dialog, self.studio_account('42', 'alice'), saved)
        accounts = self.store.load()
        self.assertEqual(len(accounts), 2)
        self.assertEqual((accounts[1]['label'], accounts[1]['user_id']), ('@alice', '42'))
        self.assertIn('_staging', factory.call_args.kwargs['output_dir'])
        self.assertFalse(os.path.exists(factory.call_args.kwargs['output_dir']))

    def test_studio_import_same_user_updates_existing_account(self):
        self.store.update(self.first['id'], user_id='42', username='alice')
        dialog = self.dialog()
        saved = self.cookie_file('studio.json', [{'name': 'sessionid', 'value': 'NEW'}])
        self.run_studio_import(dialog, self.studio_account('42', 'alice'), saved)
        accounts = self.store.load()
        self.assertEqual(len(accounts), 1)
        copied = json.loads(Path(self.store.cookies_path(accounts[0])).read_text())
        self.assertEqual(copied[0]['value'], 'NEW')
        self.assertEqual(dialog.cookies_updated, {accounts[0]['id']})

    def test_studio_import_does_not_overwrite_cookies_of_an_account_streaming_in_the_background(self):
        self.store.update(self.first['id'], user_id='42', username='alice')
        dialog = self.dialog()
        saved = self.cookie_file('studio.json', [{'name': 'sessionid', 'value': 'NEW'}])
        with patch.object(dialog, 'is_running', return_value=True):
            self.run_studio_import(dialog, self.studio_account('42', 'alice'), saved)
        self.assertEqual(dialog.cookies_updated, set())
        self.assertIn('streaming', dialog.status_label.text())

    def test_close_is_ignored_while_studio_read_is_running(self):
        dialog = self.dialog()
        dialog.busy = True
        dialog.reject()
        self.assertEqual(dialog.result(), 0)
        dialog.busy = False
        dialog.show()
        dialog.reject()
        self.assertFalse(dialog.isVisible())


class PanelIntegrationTests(unittest.TestCase):
    setUpClass = classmethod(base.ModeTests.setUpClass.__func__)
    setUp = base.ModeTests.setUp
    window = base.ModeTests.window

    def switch(self, window, account_id):
        with patch.object(window, 'refresh_account_info'), patch.object(window, 'check_cookies'), \
             patch.object(window, 'ensure_device_identifiers'):
            return window.switch_account(account_id)

    def test_account_list_shows_accounts_and_selecting_a_row_switches(self):
        w = self.window()
        second = w.account_store.create(label='Second')
        w.refresh_account_list()
        self.assertEqual(w.account_list.count(), 2)
        self.assertIn('Offline', w.account_list.item(1).text())
        with patch.object(w, 'switch_account', return_value=True) as switch:
            w.account_list.setCurrentRow(1)
        switch.assert_called_once_with(second['id'])

    def test_clicking_a_row_switches_for_real_exactly_once(self):
        w = self.window()
        second = w.account_store.create(label='Second')
        w.refresh_account_list()
        with patch.object(w, 'refresh_account_info'), patch.object(w, 'check_cookies'),              patch.object(w, 'ensure_device_identifiers'),              patch.object(w, 'on_account_row_changed', wraps=w.on_account_row_changed) as handler:
            w.account_list.setCurrentRow(1)
        self.assertEqual(w.account_id, second['id'])
        self.assertEqual(w.account_list.currentRow(), 1)
        handler.assert_called_once()

    def test_reload_after_manager_picks_up_new_label_and_cookies(self):
        w = self.window()
        w.account_store.update(w.account_id, label='Renamed')
        with patch.object(w, 'check_cookies') as check, patch.object(w, 'refresh_account_info') as info:
            w.reload_current_account()
            check.assert_not_called()  # a rename alone keeps the loaded session
            self.assertIn('Renamed', w.windowTitle())
            w.reload_current_account({w.account_id})  # cookies replaced in place
        check.assert_called_once()
        info.assert_called_once()

    def test_refused_switch_restores_selection(self):
        w = self.window()
        w.account_store.create(label='Second')
        w.refresh_account_list()
        with patch.object(w, 'switch_account', return_value=False):
            w.account_list.setCurrentRow(1)
        self.assertEqual(w.account_list.currentRow(), 0)

    def test_list_marks_live_account(self):
        w = self.window()
        w.is_live = True
        w.refresh_account_list()
        self.assertIn('LIVE', w.account_list.item(0).text())

    def test_manage_accounts_menu_entry_opens_dialog(self):
        w = self.window()
        self.assertEqual(w.account_menu.actions()[0].text(), 'Manage accounts…')
        with patch('Libs.account_manager_ui.AccountManagerDialog') as dialog,              patch.object(w, 'reload_current_account') as reload:
            w.open_account_manager()
        dialog.assert_called_once()
        dialog.return_value.exec.assert_called_once()
        dialog.return_value.deleteLater.assert_called_once()
        reload.assert_called_once_with(dialog.return_value.cookies_updated)

    def test_reload_leaves_session_alone_while_live(self):
        w = self.window()
        w.is_live = True
        with patch.object(w, 'check_cookies') as check, patch.object(w, '_reset_account_state') as reset:
            w.reload_current_account({w.account_id})
        check.assert_not_called()
        reset.assert_not_called()

    def test_activate_request_switches_to_given_account(self):
        w = self.window()
        second = w.account_store.create(label='Second')
        replies = []
        with patch.object(w, 'switch_account', return_value=True) as switch:
            w.handle_panel_request('activate', {'account_id': second['id']}, lambda result=None, error=None: replies.append((result, error)))
            w.handle_panel_request('activate', {}, lambda result=None, error=None: replies.append((result, error)))
            w.handle_panel_request('nope', {}, lambda result=None, error=None: replies.append((result, error)))
        switch.assert_called_once_with(second['id'])
        self.assertEqual(replies, [({}, None), ({}, None), (None, 'Unknown command')])


if __name__ == '__main__':
    unittest.main()
