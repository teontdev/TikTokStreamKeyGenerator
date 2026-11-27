"""Panel side of the panel/agent split: the window mirrors the agent and never owns the stream itself."""
import json
import os
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

from tests import test_client_modes as base
from tests.gui_helpers import AgentStub, drive_workflow, wait_until

gui = base.gui


def room(**overrides):
    fields = dict(streamUrl='rtmp://example.invalid/live/main?sign=SECRET', multiStreamUrl='', roomId='100',
                  streamId='200', ownerUserId='300', streamShareUrl='https://tiktok.example/share', endStream=Mock())
    fields.update(overrides)
    return SimpleNamespace(**fields)


class PanelAgentTests(unittest.TestCase):
    setUpClass = classmethod(base.ModeTests.setUpClass.__func__)
    setUp = base.ModeTests.setUp

    def window(self):
        Path(self.path).write_text(json.dumps(self.config))
        (Path(self.temp.name) / 'accounts.json').unlink(missing_ok=True)
        shutil.rmtree(Path(self.temp.name) / 'accounts', ignore_errors=True)
        window = base.ModeTests.window(self)
        window.device_initialization_attempted = True
        return window

    def click_when_box_opens(self, text):
        def click():
            for box in gui.QApplication.topLevelWidgets():
                if isinstance(box, QMessageBox) and box.isVisible():
                    for button in box.buttons():
                        if button.text().replace('&', '') == text:
                            button.click()
                            return
            QTimer.singleShot(20, click)
        QTimer.singleShot(0, click)

    # -- Go Live hand-off -------------------------------------------------------------
    def test_hand_off_sends_the_room_to_the_agent_and_shows_its_obs_endpoint(self):
        w = self.window()
        agent = AgentStub(w)
        stream = room()
        drive_workflow(w.hand_off_to_agent(stream, 'US', False, resumed=False))
        self.assertEqual(agent.commands(), ['ensure', 'start'])
        args = agent.calls[1][1]
        self.assertEqual((args['room_id'], args['stream_id'], args['anchor_id'], args['stream_url'], args['dual_layout']),
                         ('100', '200', '300', stream.streamUrl, False))
        self.assertTrue(w.is_live and w.local_proxy_active)
        self.assertFalse(w.local_proxy_starting)
        self.assertEqual(w.current_room_id, '100')
        self.assertIn('rtmp://127.0.0.1:19350', w.url_output.text())
        stream.endStream.assert_not_called()

    def test_failed_start_ends_a_room_created_for_this_attempt(self):
        w = self.window()
        agent = AgentStub(w, errors={'start': 'FFmpeg proxy exited early'})
        stream = room()
        with self.assertRaisesRegex(RuntimeError, '(?s)Could not start the local FFmpeg proxy.*exited early'):
            drive_workflow(w.hand_off_to_agent(stream, 'US', False, resumed=False))
        stream.endStream.assert_called_once()
        self.assertFalse(w.is_live or w.local_proxy_starting)

    def test_failed_start_keeps_a_resumed_room(self):
        w = self.window()
        AgentStub(w, errors={'start': 'FFmpeg proxy exited early'})
        stream = room()
        with self.assertRaises(RuntimeError):
            drive_workflow(w.hand_off_to_agent(stream, 'US', False, resumed=True))
        stream.endStream.assert_not_called()

    def test_agent_that_cannot_be_started_ends_the_new_room(self):
        w = self.window()
        agent = AgentStub(w, ensure_error='Background stream process did not start.')
        stream = room()
        with self.assertRaisesRegex(RuntimeError, 'did not start'):
            drive_workflow(w.hand_off_to_agent(stream, 'US', False, resumed=False))
        self.assertEqual(agent.commands(), ['ensure'])
        stream.endStream.assert_called_once()

    def test_end_failure_of_the_cleanup_does_not_hide_the_start_failure(self):
        w = self.window()
        AgentStub(w, errors={'start': 'boom'})
        stream = room(endStream=Mock(side_effect=RuntimeError('already ended')))
        with self.assertRaisesRegex(RuntimeError, 'boom'):
            drive_workflow(w.hand_off_to_agent(stream, 'US', False, resumed=False))

    def test_go_live_is_refused_while_the_account_is_already_live_in_the_background(self):
        w = self.window()
        agent = AgentStub(w)
        agent.set_state('live')
        with patch.object(w, 'get_selected_topic_id', return_value='1'), patch.object(w, 'show_error') as error,                 patch.object(w, 'stream_factory') as factory:
            w.generate_stream()
            wait_until(lambda: error.called)
        error.assert_called_once()
        self.assertIn('already live', error.call_args.args[0])
        factory.assert_not_called()

    # -- mirroring ----------------------------------------------------------------------
    def test_end_through_the_agent_takes_the_panel_offline(self):
        w = self.window()
        agent = AgentStub(w)
        w.apply_agent_snapshot(agent.set_state('live'))
        self.assertTrue(w.is_live)
        with patch.object(w, 'show_info'), patch.object(w, 'show_error') as error:
            w.end_stream()
            wait_until(lambda: w._foreground_task is None)
        error.assert_not_called()
        self.assertEqual(agent.commands(), ['end'])
        self.assertFalse(w.is_live or w.local_proxy_active)
        self.assertEqual(w.url_output.text(), '')

    def test_state_event_from_another_process_updates_the_selected_account(self):
        w = self.window()
        agent = AgentStub(w)
        w.on_agent_state_changed(w.account_id, agent.set_state('paused'))
        self.assertTrue(w.is_live and w.is_paused)
        w.on_agent_state_changed(w.account_id, {})
        self.assertFalse(w.is_live)

    def test_state_event_during_a_foreground_task_is_applied_after_it(self):
        w = self.window()
        agent = AgentStub(w)
        w._foreground_task = object()
        w.on_agent_state_changed(w.account_id, agent.set_state('live'))
        self.assertFalse(w.is_live)
        w._foreground_task = None
        w.after_foreground_task()
        self.assertTrue(w.is_live)

    def test_state_of_another_account_only_refreshes_the_account_list(self):
        w = self.window()
        other = w.account_store.create(label='Other')
        agent = AgentStub(w)
        w.on_agent_state_changed(other['id'], agent.set_state('live'))
        self.assertFalse(w.is_live)

    def test_losing_the_agent_mid_live_shows_one_message_and_goes_offline(self):
        w = self.window()
        agent = AgentStub(w)
        w.apply_agent_snapshot(agent.set_state('live'))
        agent.current = None
        with patch.object(w, 'show_error') as error:
            w.on_agent_lost(w.account_id, {'state': 'live'})
        error.assert_called_once()
        self.assertIn('stopped', error.call_args.args[0])
        self.assertFalse(w.is_live)
        self.assertIn(w.account_id, w._lost_accounts)

    def test_agent_events_are_shown_only_for_the_selected_account(self):
        w = self.window()
        other = w.account_store.create(label='Other')
        with patch.object(w, 'show_info') as info, patch.object(w, 'show_error') as error:
            w.on_agent_event(other['id'], 'ended_remotely', {'message': 'x'})
            w.on_agent_event(w.account_id, 'ended_remotely', {'message': 'TikTok ended it'})
            w.on_agent_event(w.account_id, 'proxy_error', {'message': 'proxy died'})
        info.assert_called_once_with('TikTok ended it')
        error.assert_called_once_with('proxy died')

    def test_account_row_shows_the_agent_state(self):
        w = self.window()
        agent = AgentStub(w)
        agent.set_state('paused')
        self.assertIn('Paused', w.account_row_text(w.account_store.get(w.account_id)))

    def test_cookie_import_login_and_device_settings_are_locked_while_the_agent_streams(self):
        w = self.window()
        agent = AgentStub(w)
        w.apply_agent_snapshot(agent.set_state('live'))
        for control in (w.login_button, w.browse_cookies_button, w.cookies_path_edit, w.device_type_combo,
                        w.device_settings_button):
            self.assertFalse(control.isEnabled(), control)
        w.apply_agent_snapshot(None)
        for control in (w.browse_cookies_button, w.cookies_path_edit, w.device_type_combo):
            self.assertTrue(control.isEnabled(), control)

    def test_safety_event_updates_the_violation_count_on_the_account_row(self):
        w = self.window()
        other = w.account_store.create(label='Other')
        agent = AgentStub(w)
        agent.set_state('live')
        w.on_agent_event(w.account_id, 'safety', {'status': 'WARN', 'active_violation_count': 2})
        self.assertIn('2 violations', w.account_row_text(w.account_store.get(w.account_id)))
        w.on_agent_event(other['id'], 'safety', {'status': 'WARN', 'active_violation_count': 1})
        self.assertIn('1 violation', w.account_row_text(other))
        w.on_agent_state_changed(w.account_id, agent.set_state('live', safety={'active_violation_count': 0}))
        self.assertNotIn('violation', w.account_row_text(w.account_store.get(w.account_id)))

    def test_remote_end_notice_is_not_repeated_while_a_task_reports_it(self):
        w = self.window()
        with patch.object(w, 'show_info') as info:
            w._foreground_task = object()
            w.on_agent_event(w.account_id, 'ended_remotely', {'message': 'TikTok ended it'})
            w._foreground_task = None
        info.assert_not_called()

    def test_agent_lost_while_a_new_room_is_handed_over_is_left_to_the_hand_off_error(self):
        w = self.window()
        w._foreground_task = object()
        with patch.object(w, 'show_error') as error:
            w.on_agent_lost(w.account_id, {'state': 'starting'})
        w._foreground_task = None
        error.assert_not_called()

    # -- closing --------------------------------------------------------------------------
    def test_closing_with_a_live_stream_asks_and_cancel_keeps_the_panel_open(self):
        w = self.window()
        agent = AgentStub(w)
        agent.set_state('live')
        w.agent_hub.live_accounts = lambda: [w.account_id]
        with patch.object(w.agent_hub, 'close') as close:
            self.click_when_box_opens('Cancel')
            self.assertFalse(w.close())
            close.assert_not_called()
            self.click_when_box_opens('Close panel')
            self.assertTrue(w.close())
            close.assert_called_once()

    def test_closing_without_a_live_stream_does_not_ask(self):
        w = self.window()
        with patch.object(gui, 'QMessageBox') as box, patch.object(w.agent_hub, 'close') as close:
            self.assertTrue(w.close())
        box.assert_not_called()
        close.assert_called_once()

    def test_cancelled_close_does_not_close_the_panel_after_the_next_task(self):
        w = self.window()
        AgentStub(w).set_state('live')
        w.agent_hub.live_accounts = lambda: [w.account_id]
        w._close_after_task = True  # set by an X click while a task was running
        self.click_when_box_opens('Cancel')
        self.assertFalse(w.close())
        self.assertFalse(w._close_after_task)
        w.agent_hub.live_accounts = lambda: []  # let the cleanup close the window without asking


    # -- Telegram settings ----------------------------------------------------------------
    def test_telegram_settings_are_saved_to_config_and_loaded_back(self):
        w = self.window()
        w.telegram_enabled_checkbox.setChecked(True)
        w.telegram_chat_id_edit.setText(' -1001 ')
        w.save_config(show_message=False)
        saved = json.loads(Path(self.path).read_text())
        self.assertEqual((saved['telegram_enabled'], saved['telegram_chat_id']), (True, '-1001'))
        w.telegram_enabled_checkbox.setChecked(False)
        w.telegram_chat_id_edit.setText('')
        w.load_config()
        self.assertTrue(w.telegram_enabled_checkbox.isChecked())
        self.assertEqual(w.telegram_chat_id_edit.text(), '-1001')

    def test_notifications_page_is_disabled_without_a_bot_token(self):
        with patch.object(gui.telegram_notify, 'is_configured', return_value=False):
            w = self.window()
        self.assertIn('notifications', w.settings_pages)
        self.assertFalse(w.telegram_chat_id_edit.isEnabled() or w.telegram_test_button.isEnabled())
        self.assertIn('no Telegram bot token', w.telegram_status_label.text())


if __name__ == '__main__':
    unittest.main()
