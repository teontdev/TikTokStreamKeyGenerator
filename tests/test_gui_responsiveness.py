"""Delayed workers must leave Qt timers running and restore UI state safely."""
import contextlib
import io
import os
import json
import shutil
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock, patch
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QTimer, QCoreApplication, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget
from Libs.gui_tasks import BackgroundTask, Work, ForegroundTask
from Libs.live_chat import RoomStatsUpdate
from tests import test_client_modes as base
from tests.gui_helpers import AgentStub

gui = base.gui


def wait_until(predicate, seconds=3):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(10)
    if not predicate():
        raise AssertionError('Qt operation did not complete')


class ResponsiveTests(unittest.TestCase):
    setUpClass = classmethod(base.ModeTests.setUpClass.__func__)
    setUp = base.ModeTests.setUp

    def window(self):
        Path(self.path).write_text(json.dumps(self.config))
        # Every window starts from the legacy config, as before accounts existed.
        (Path(self.temp.name) / 'accounts.json').unlink(missing_ok=True)
        shutil.rmtree(Path(self.temp.name) / 'accounts', ignore_errors=True)
        window = base.ModeTests.window(self)
        window._game_tags_loading = False
        window.device_initialization_attempted = True
        window.games = {'1': 'Test game'}
        window.topic_combo.setCurrentText('Gaming')
        window.game_combo.addItem('Test game')
        window.game_combo.setCurrentText('Test game')
        cookie_status = patch.object(window, 'get_cookie_file_status', return_value=(True, 'Fixture cookies'))
        cookie_status.start()
        self.addCleanup(cookie_status.stop)
        return window

    def hold(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        threads = []
        def delayed(*_, **__):
            threads.append(threading.get_ident())
            started.set()
            if not release.wait(3):
                raise RuntimeError('Test worker not released')
            return True
        return started, release, threads, delayed

    def check_responsive(self, window, started):
        wait_until(started.is_set)
        ticks = []
        timer = QTimer(window)
        timer.setInterval(5)
        timer.timeout.connect(lambda: ticks.append(1))
        timer.start()
        for _ in range(10):
            QTest.qWait(10)
        timer.stop()
        self.assertGreaterEqual(len(ticks), 3)

    def test_pause_resume_and_end_do_not_block_qt_or_allow_duplicate_actions(self):
        for method, command, paused in (('pause_stream', 'pause', False),
                                        ('resume_stream', 'resume', True),
                                        ('end_stream', 'end', False)):
            with self.subTest(method=method):
                w = self.window()
                agent = AgentStub(w)
                w.apply_agent_snapshot(agent.set_state('paused' if paused else 'live'))
                agent.hold = True
                with patch.object(w, 'ensure_rapidapi_signer', return_value=True), \
                     patch.object(w, 'show_info'), patch.object(w, 'show_error') as error, \
                     patch.object(w, 'refresh_realtime_stats'), patch.object(w, 'refresh_audience_safety'):
                    task = getattr(w, method)()
                    self.assertIsNone(getattr(w, method)())
                    self.check_responsive(w, SimpleNamespace(is_set=lambda: bool(agent.pending)))
                    self.assertTrue(task.dialog.isVisible())
                    self.assertFalse(w.end_live_button.isEnabled())
                    self.assertFalse(w.device_type_combo.isEnabled())
                    agent.release()
                    wait_until(lambda: w._foreground_task is None)
                    error.assert_not_called()
                self.assertEqual(agent.commands(), [command])
                self.assertEqual(w.is_live, method != 'end_stream')
                self.assertEqual(w.is_paused, method == 'pause_stream')

    def test_agent_failure_restores_controls_and_shows_the_agent_message(self):
        w = self.window()
        agent = AgentStub(w, errors={'pause': 'TikTok rejected the pause request'})
        w.apply_agent_snapshot(agent.set_state('live'))
        with patch.object(w, 'show_error') as error:
            w.pause_stream()
            wait_until(lambda: w._foreground_task is None)
        error.assert_called_once()
        self.assertEqual(str(error.call_args.args[0]), 'TikTok rejected the pause request')
        self.assertTrue(w.is_live)
        self.assertFalse(w.is_paused)
        self.assertTrue(w.pause_live_button.isEnabled())
        self.assertTrue(w.end_live_button.isEnabled())

    def test_client_mode_unlocks_after_start_end_and_delayed_safety_completion(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                w = self.window()
                w.workspace_stack.setCurrentWidget(w.workspace_pages['audience'])  # spec 003: audience loads on its tab
                agent = AgentStub(w)
                safety_started, safety_release, _, safety_hold = self.hold()
                stream = MagicMock()
                stream.__enter__.return_value = stream
                stream.getCreateRoomInfo.return_value = {'data': {}}
                stream.getContinuableStreamInfo.return_value = {'has_room': False}
                stream.createStream.return_value = True
                stream.endStream.return_value = True
                for name, value in {'roomId': '100', 'streamId': '200', 'ownerUserId': '300',
                                    'streamUrl': 'rtmp://example.invalid/live/a', 'baseStreamUrl': '', 'streamKey': '',
                                    'multiStreamUrl': '', 'multiStreamKey': '', 'streamShareUrl': ''}.items():
                    setattr(stream, name, value)

                def safety(**kwargs):
                    safety_hold()
                    if fail:
                        raise RuntimeError('Delayed safety failure')
                    return {'total': 1}
                # While live only the audience is fetched (spec 002 D6); it is the delayed call here.
                stream.getOnlineAudience.side_effect = safety
                stream.getViolationStatus.return_value = {'status': 'OK'}  # refreshes after the live ended
                with patch.object(w, 'stream_factory', return_value=lambda: stream), \
                     patch.object(w, 'ensure_rapidapi_signer', return_value=True), \
                     patch.object(w, 'show_info'), patch.object(w, 'show_error') as error:
                    w.generate_stream()
                    wait_until(lambda: w._foreground_task is None and w.is_live)
                    wait_until(safety_started.is_set)
                    self.assertEqual(agent.commands(), ['ensure', 'start'])
                    w.end_stream()
                    wait_until(lambda: w._foreground_task is None)
                    self.assertFalse(w.is_live)
                    self.assertFalse(w.device_type_combo.isEnabled())
                    safety_release.set()
                    wait_until(lambda: not w.audience_safety_in_flight)
                    self.assertTrue(w.device_type_combo.isEnabled())
                    self.assertTrue(w.device_settings_button.isEnabled())
                    w.device_type_combo.setCurrentIndex(1)
                    self.assertEqual(w.device_type, 'mobile')
                    error.assert_not_called()

    def run_audience_safety(self, w, force=False):
        stream = MagicMock()
        stream.__enter__.return_value = stream
        stream.getOnlineAudience.return_value = {'total': 3}
        stream.getViolationStatus.return_value = {'status': 'OK'}
        with patch.object(w, 'stream_factory', return_value=lambda: stream):
            w.refresh_audience_safety(force=force)
            wait_until(lambda: not w.audience_safety_in_flight)
        return stream

    def test_live_panel_leaves_violation_checks_to_the_agent(self):  # spec 002 D6
        w = self.window()
        w.workspace_stack.setCurrentWidget(w.workspace_pages['audience'])
        agent = AgentStub(w)
        w.apply_agent_snapshot(agent.set_state('live'))
        w.app_in_focus = True
        w.violation_status_output.setText('previous')
        w._safety_fetched_at = 0.0  # details already loaded once (empty ones trigger a forced fetch)
        w._populate_violation_table = Mock()
        w.on_agent_event(w.account_id, 'safety', {'status': 'Warning', 'active_violation_count': 2})
        self.assertIn('Warning (2 active)', w.violation_status_output.text())
        stream = self.run_audience_safety(w)
        stream.getOnlineAudience.assert_called_once()
        stream.getViolationStatus.assert_not_called()
        w._populate_violation_table.assert_not_called()  # last details stay on screen
        self.assertIn('Monitored by the background stream', w.violation_status_output.text())
        self.run_audience_safety(w, force=True).getViolationStatus.assert_called_once()
        w.app_in_focus = False  # unfocused and live: nothing to fetch, no worker at all
        self.run_audience_safety(w).getViolationStatus.assert_not_called()

    def test_poll_cadence_follows_focus_and_live_state(self):  # spec 002 D7/D8
        w = self.window()
        w.stats_source_combo.setCurrentIndex(w.stats_source_combo.findData('poll'))  # spec 004: timer exists in poll mode only
        w.app_in_focus = True
        w.workspace_stack.setCurrentWidget(w.workspace_pages['audience'])
        w.sync_audience_safety_timer()
        self.assertTrue(w.audience_safety_timer.isActive())
        self.assertEqual(w.audience_safety_timer.interval(), gui.IDLE_VIOLATION_POLL_MS)
        agent = AgentStub(w)
        w.apply_agent_snapshot(agent.set_state('live'))
        self.assertEqual(w.audience_safety_timer.interval(), gui.AUDIENCE_SAFETY_LIVE_POLL_MS)
        self.assertEqual(w.realtime_stats_timer.interval(), gui.REALTIME_STATS_POLL_MS)
        with patch.object(w, 'refresh_realtime_stats'), patch.object(w, 'refresh_audience_safety'):
            w.app_in_focus = False
            w.sync_polling_focus()
            self.assertFalse(w.audience_safety_timer.isActive())
            self.assertFalse(w.realtime_stats_timer.isActive())
            w.set_stream_state(is_live=False)
            self.assertFalse(w.audience_safety_timer.isActive())

    def test_empty_or_stale_safety_details_fetch_immediately(self):  # spec 002 review: no 5-min blank panel
        w = self.window()
        w.app_in_focus = True
        w.workspace_stack.setCurrentWidget(w.workspace_pages['safety'])  # spec 003 D4: live details load on this tab
        for live, fetched_at, expected in ((False, None, [False]), (True, None, [True]),
                                           (False, gui.time.monotonic(), []), (True, 0.0, []),
                                           (False, gui.time.monotonic() - 301, [False])):
            with self.subTest(live=live, fetched_at=fetched_at):
                w.is_live, w._safety_fetched_at = live, fetched_at
                with patch.object(w, 'refresh_audience_safety') as refresh:
                    w.sync_audience_safety_timer()
                    QTest.qWait(30)  # let the singleShot(0) fire
                self.assertEqual([c.kwargs['force'] for c in refresh.call_args_list], expected)
        # stream ended while an audience-only poll was in flight: its result re-schedules the dropped fetch
        w.is_live, w._safety_fetched_at = False, None
        with patch.object(w, 'refresh_audience_safety') as refresh:
            w.apply_audience_safety({'audience': {}, 'safety': None, 'account_id': w.account_id})
            QTest.qWait(30)
        refresh.assert_called_once_with(force=False)

    def test_live_polling_follows_the_open_tab(self):  # spec 003 D1-D5
        w = self.window()
        w.stats_source_combo.setCurrentIndex(w.stats_source_combo.findData('poll'))  # spec 004: non-force polls exist in poll mode only
        w.app_in_focus = True
        w.set_stream_state(is_live=True)
        w.current_room_id = 'room-1'
        w._safety_fetched_at = 0.0  # details already loaded: no forced first fetch in this test
        w.sync_realtime_stats_timer()
        w.sync_audience_safety_timer()
        self.assertFalse(w.realtime_stats_timer.isActive())  # LIVE tab: nothing on screen to refresh
        self.assertFalse(w.audience_safety_timer.isActive())
        with patch.object(gui.threading, 'Thread') as thread:
            w.refresh_realtime_stats()
        thread.assert_not_called()
        forced = self.run_audience_safety(w, force=True)  # e.g. after Go Live, from the LIVE tab
        forced.getOnlineAudience.assert_not_called()
        self.assertEqual(forced.getViolationStatus.call_args.kwargs['room_id'], 'room-1')  # room info still read
        with patch.object(w, 'refresh_realtime_stats') as stats, patch.object(w, 'refresh_audience_safety') as audience:
            w.show_workspace_view('stats')
            self.assertTrue(w.realtime_stats_timer.isActive())
            self.assertEqual(w.realtime_stats_timer.interval(), gui.REALTIME_STATS_POLL_MS)
            stats.assert_called_once_with()
            w.show_workspace_view('stats')  # unchanged page: no extra refresh
            stats.assert_called_once_with()
            w.app_in_focus = False  # focus gating (spec 002) still applies on the right tab
            w.sync_realtime_stats_timer()
            self.assertFalse(w.realtime_stats_timer.isActive())
            w.app_in_focus = True
            w.show_workspace_view('audience')
            self.assertFalse(w.realtime_stats_timer.isActive())
            self.assertTrue(w.audience_safety_timer.isActive())
            self.assertEqual(w.audience_safety_timer.interval(), gui.AUDIENCE_SAFETY_LIVE_POLL_MS)
            audience.assert_called_with()
        self.run_audience_safety(w).getOnlineAudience.assert_called_once()
        with patch.object(w, 'refresh_realtime_stats'), patch.object(w, 'refresh_audience_safety'):
            w.show_workspace_view('live')
        self.assertFalse(w.audience_safety_timer.isActive())
        with patch.object(gui.threading, 'Thread') as thread:
            w.refresh_realtime_stats(force=True)  # Refresh Stats button works from any tab
        thread.assert_called_once()

    def live_stats_window(self, source=None, tab='stats'):
        w = self.window()
        if source:
            w.stats_source_combo.setCurrentIndex(w.stats_source_combo.findData(source))
        w.app_in_focus = True
        w.current_room_id = 'room-1'
        w.set_stream_state(is_live=True)
        w.workspace_stack.setCurrentWidget(w.workspace_pages[tab])
        return w

    def stats_texts(self, w):
        return (w.live_status_stats_output.text(), w.live_viewer_count_output.text(), w.like_count_output.text())

    def test_stats_source_defaults_to_socket_without_automatic_requests(self):  # spec 004 D3/D4
        w = self.live_stats_window()
        self.assertEqual(w.stats_source_combo.currentData(), 'socket')
        w.sync_realtime_stats_timer()
        self.assertFalse(w.realtime_stats_timer.isActive())
        with patch.object(gui.threading, 'Thread') as thread, patch.object(w, 'stream_factory') as factory:
            w.refresh_realtime_stats()
        thread.assert_not_called()
        factory.assert_not_called()

    def test_socket_stats_fill_viewers_and_likes_on_any_tab_and_focus(self):  # spec 004 D4/D9
        for tab, focus in (('stats', True), ('live', True), ('live', False)):
            with self.subTest(tab=tab, focus=focus):
                w = self.live_stats_window(tab=tab)
                w.app_in_focus = focus
                self.assertEqual(w.new_fans_count_output.placeholderText(), '—')
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    w.chat_client.on_stats(RoomStatsUpdate('room-1', 120, 5000))  # the wiring built by sync_chat
                    w.on_chat_stats((w._chat_generation, RoomStatsUpdate('room-1', viewer_count=130)))
                self.assertEqual(out.getvalue().count('Live socket stats active'), 1)  # once per connection
                self.assertEqual(self.stats_texts(w), ('Live', '130', '5,000'))
                self.assertEqual(w.viewer_count_output.text(), '')

    def test_force_refresh_in_socket_mode_still_reads_both_endpoints(self):  # spec 004 D4
        w = self.live_stats_window()
        stream = MagicMock()
        stream.__enter__.return_value = stream
        stream.getRealtimeStats.return_value = {'is_live': True, 'watch_count': 9}
        stream.getTrendsStats.return_value = {'current_viewers': 4}
        with patch.object(w, 'stream_factory', return_value=lambda: stream):
            w.refresh_realtime_stats(force=True)
            wait_until(lambda: not w.realtime_stats_in_flight)
        stream.getRealtimeStats.assert_called_once()
        stream.getTrendsStats.assert_called_once()
        self.assertEqual((w.viewer_count_output.text(), w.live_viewer_count_output.text()), ('9', '4'))

    def test_switching_the_source_resets_the_fields_and_the_poll_timer(self):  # spec 004 D6/D7
        w = self.live_stats_window()
        w.on_chat_stats((w._chat_generation, RoomStatsUpdate('room-1', 120, 5000)))
        with patch.object(w, 'refresh_realtime_stats') as refresh:
            w.stats_source_combo.setCurrentIndex(w.stats_source_combo.findData('poll'))
            refresh.assert_called_once_with()
        self.assertEqual(self.stats_texts(w), ('', '', ''))
        self.assertEqual(w.new_fans_count_output.placeholderText(), '')
        self.assertTrue(w.realtime_stats_timer.isActive())
        self.assertEqual(w.realtime_stats_timer.interval(), gui.REALTIME_STATS_POLL_MS)
        w.on_chat_stats((w._chat_generation, RoomStatsUpdate('room-1', 121, 5001)))  # poll mode ignores the socket
        self.assertEqual(self.stats_texts(w), ('', '', ''))
        w.stats_source_combo.setCurrentIndex(w.stats_source_combo.findData('socket'))
        self.assertFalse(w.realtime_stats_timer.isActive())
        self.assertEqual(self.stats_texts(w), ('Live', '121', '5,001'))  # latest socket numbers come back
        self.assertEqual(w.account_store.load_profile(w.account_id)['stats_source'], 'socket')

    def test_stale_generation_is_ignored_and_stop_chat_forgets_socket_stats(self):  # spec 004 D8
        w = self.live_stats_window()
        w.on_chat_stats((w._chat_generation - 1, RoomStatsUpdate('room-1', 120, 5000)))
        self.assertEqual(self.stats_texts(w), ('', '', ''))
        self.assertIsNone(w._socket_stats)
        w.on_chat_stats((w._chat_generation, RoomStatsUpdate('room-1', 120, 5000)))
        self.assertEqual(w._socket_stats, {'room_id': 'room-1', 'viewers': 120, 'likes': 5000})
        w.stop_chat()
        self.assertIsNone(w._socket_stats)
        w.on_chat_stats((w._chat_generation, RoomStatsUpdate('room-1', 7, 8)))  # no client: dropped
        self.assertIsNone(w._socket_stats)

    def test_idle_violation_check_ignores_the_tab_and_live_details_wait_for_safety(self):  # spec 003 D3/D4
        w = self.window()
        w.app_in_focus = True
        with patch.object(w, 'refresh_audience_safety') as idle_fetch:
            w.sync_audience_safety_timer()
            QTest.qWait(30)
        idle_fetch.assert_called_once_with(force=False)
        self.assertTrue(w.audience_safety_timer.isActive())  # not live, LIVE tab open
        self.assertEqual(w.audience_safety_timer.interval(), gui.IDLE_VIOLATION_POLL_MS)
        w.is_live, w._safety_fetched_at = True, None
        with patch.object(w, 'refresh_audience_safety') as refresh:
            w.sync_audience_safety_timer()
            QTest.qWait(30)
            refresh.assert_not_called()
            w.workspace_stack.setCurrentWidget(w.workspace_pages['safety'])
            w.sync_audience_safety_timer()
            QTest.qWait(30)
        refresh.assert_called_once_with(force=True)
        self.assertFalse(w.audience_safety_timer.isActive())  # Safety tab shows the agent's status, no polling

    def test_stats_success_and_failure_restore_mode_control_after_end(self):
        for failed in (False, True):
            with self.subTest(failed=failed):
                w = self.window()
                w.set_stream_state(is_live=True)
                w.realtime_stats_in_flight = True
                w.set_stream_state(is_live=False)
                self.assertFalse(w.device_type_combo.isEnabled())
                if failed:
                    w.realtime_stats_failed.emit(RuntimeError('Fixture stats failure'))
                else:
                    w.realtime_stats_loaded.emit({'is_live': False})
                self.assertTrue(w.device_type_combo.isEnabled())
                self.assertFalse(w.refresh_stats_button.isEnabled())
                w.device_type_combo.setCurrentIndex(1)
                self.assertEqual(w.device_type, 'mobile')

    def test_go_live_room_check_runs_in_worker(self):
        w = self.window()
        started, release, threads, delayed = self.hold()
        stream = MagicMock()
        stream.__enter__.return_value = stream
        def info(**kwargs):
            delayed()
            return {'data': {}}
        stream.getCreateRoomInfo.side_effect = info
        stream.getContinuableStreamInfo.return_value = {'has_room': False}
        stream.createStream.return_value = False
        with patch.object(w, 'stream_factory', return_value=lambda: stream), \
             patch.object(w, 'ensure_rapidapi_signer', return_value=True), \
             patch.object(w, 'show_error') as error:
            w.generate_stream()
            self.check_responsive(w, started)
            release.set()
            wait_until(lambda: w._foreground_task is None)
            error.assert_not_called()
        self.assertFalse(w.is_live)
        self.assertNotEqual(threads[0], threading.get_ident())

    def test_game_list_does_not_delay_window_construction_and_preserves_saved_id(self):
        started, release, threads, delayed = self.hold()
        def games():
            delayed()
            return {'42': 'Saved game'}
        with patch.object(gui, 'fetch_game_tags', games):
            w = base.ModeTests.window(self)
            self.assertFalse(started.is_set())
            w._config_extra['game_tag_id'] = '42'
            self.check_responsive(w, started)
            self.assertEqual(w.get_selected_game_id(), '42')
            release.set()
            wait_until(lambda: not w._game_tags_loading)
            self.assertEqual(w.game_combo.currentText(), 'Saved game')
        self.assertNotEqual(threads[0], threading.get_ident())

    def test_callbacks_after_owner_destruction_are_not_delivered(self):
        started, release, threads, delayed = self.hold()
        owner = QWidget()
        success, failure = Mock(), Mock()
        task = BackgroundTask(owner, Work(delayed), success, failure).start()
        wait_until(started.is_set)
        owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        release.set()
        QTest.qWait(50)
        success.assert_not_called()
        failure.assert_not_called()

    def test_browser_callback_wait_can_be_cancelled_and_restores_protocol(self):
        w = self.window()
        client = Mock()
        client.prepare_login.return_value = ('state', 'nonce', 'ticket')
        constructor_threads = []
        def factory(*args):
            constructor_threads.append(threading.get_ident())
            return client
        event, stop = threading.Event(), threading.Event()
        with patch.object(gui.sys, 'platform', 'win32'), \
             patch.object(gui, 'backup_protocol_registry', return_value={'command': 'fixture'}), \
             patch.object(gui, 'register_temporary_protocol_handler', return_value=True), \
             patch.object(gui, 'restore_protocol_registry') as restore, \
             patch.object(gui, 'start_callback_server', return_value=(object(), 1, event, {'url': None})), \
             patch.object(gui, 'LiveStudioBrowserLoginClient', side_effect=factory), \
             patch.object(gui.webbrowser, 'open'), patch.object(w, 'show_error') as error:
            task = w.start_browser_login_flow()
            wait_until(lambda: 'Complete login' in task.dialog.label.text())
            started = threading.Event()
            started.set()
            self.check_responsive(w, started)
            task.dialog.cancel_button.click()
            wait_until(lambda: w._foreground_task is None)
            restore.assert_called_once_with({'command': 'fixture'})
            client.close.assert_called_once()
            client.exchange_login.assert_not_called()
            client.save_cookies.assert_not_called()
            error.assert_not_called()
        self.assertNotEqual(constructor_threads[0], threading.get_ident())

    def test_macos_and_linux_login_offer_cookie_export_guide(self):
        w = self.window()
        for platform in ('darwin', 'linux'):
            with (
                self.subTest(platform=platform),
                patch.object(gui.sys, 'platform', platform),
                patch.object(gui.LoginDialog, 'load_qr_code') as load_qr,
                patch.object(gui.QDesktopServices, 'openUrl') as open_url,
                patch.object(gui, 'start_callback_server') as start_server,
            ):
                dialog = gui.LoginDialog(w)
                buttons = {button.text(): button for button in dialog.findChildren(gui.QPushButton)}
                load_qr.assert_called_once()
                self.assertNotIn('Login in Browser', buttons)
                buttons['Cookie Export Guide'].click()
                open_url.assert_called_once_with(gui.QUrl(gui.COOKIE_EXPORT_GUIDE_URL))
                dialog.reject()

                open_url.reset_mock()
                w.start_browser_login_flow()
                wait_until(lambda: w._foreground_task is None)
                open_url.assert_called_once_with(gui.QUrl(gui.COOKIE_EXPORT_GUIDE_URL))
                start_server.assert_not_called()

    def test_qr_poll_does_not_overlap_and_cancelled_confirmation_does_not_save(self):
        w = self.window()
        client = Mock()
        client.get_qrcode.side_effect = RuntimeError('Fixture has no QR image')
        with patch.object(gui, 'LiveStudioBrowserLoginClient', return_value=client):
            dialog = gui.LoginDialog(w)
            wait_until(lambda: not dialog._qr_busy)
            dialog.client, dialog.qr_token = client, 'fixture'
            client.qr_client_secret = 'secret'
            started, release, threads, delayed = self.hold()
            def poll(*args):
                delayed()
                return {'data': {'status': 'confirmed', 'client_secret': 'secret'}}
            client.check_qrconnect.side_effect = poll
            dialog.poll_qr_status()
            self.check_responsive(w, started)
            dialog.poll_qr_status()
            client.check_qrconnect.assert_called_once()
            dialog.reject()
            release.set()
            wait_until(lambda: client.close.call_count >= 2)
            QTest.qWait(50)
            client.save_cookies.assert_not_called()
            self.assertNotEqual(threads[0], threading.get_ident())
            dialog.deleteLater()

    def test_qr_close_ignores_delayed_result_and_closes_its_client(self):
        w = self.window()
        started, release, threads, delayed = self.hold()
        client = Mock()
        client.get_qrcode.side_effect = delayed
        with patch.object(gui, 'LiveStudioBrowserLoginClient', return_value=client):
            dialog = gui.LoginDialog(w)
            dialog.show()
            self.check_responsive(w, started)
            self.assertFalse(dialog.refresh_button.isEnabled())
            dialog.reject()
            release.set()
            wait_until(lambda: client.close.called)
            QTest.qWait(30)
            self.assertIsNone(dialog.qr_token)
            self.assertFalse(dialog.poll_timer.isActive())
            dialog.deleteLater()
        self.assertNotEqual(threads[0], threading.get_ident())


if __name__ == '__main__':
    unittest.main()
