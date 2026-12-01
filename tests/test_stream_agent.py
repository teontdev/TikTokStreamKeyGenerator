import errno
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from Libs import stream_agent as sa
from Libs.accounts import AccountLock, AccountStore
from Libs.error_reporting import (HostedSignerError, SignerFailureKind, hosted_signer_failure,
                                  read_proxy_error, write_proxy_error)

SECRET_URL = 'rtmp://push.example/live/stream-1?expire=1&sign=SECRETSIGN'
SECOND_URL = 'rtmp://push2.example/live/stream-2?expire=1&sign=OTHERSIGN'


class FakeServer:
    def __init__(self):
        self.events, self.subscribed, self.closed = [], [], False

    def broadcast(self, name, data=None):
        self.events.append((name, data))

    def subscribe(self, connection):
        self.subscribed.append(connection)

    def close(self):
        self.closed = True

    def names(self):
        return [name for name, _ in self.events]


class FakeProcess:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


class FakeStream:
    calls = []
    heartbeat_error = None
    end_error = None
    violations = {}

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def anchorHeartbeat(self, status, action='', signature_reuse_seconds=None, **kwargs):
        FakeStream.calls.append(('heartbeat', status))
        FakeStream.reuse.append(signature_reuse_seconds)
        if FakeStream.heartbeat_error:
            raise RuntimeError(FakeStream.heartbeat_error)
        return {'living': False}

    def pauseStream(self, **kwargs):
        FakeStream.calls.append(('pause',))

    def resumePausedStream(self, **kwargs):
        FakeStream.calls.append(('resume',))

    def endStream(self, **kwargs):
        FakeStream.calls.append(('end',))
        if FakeStream.end_error:
            raise RuntimeError(FakeStream.end_error)
        return True

    def getViolationStatus(self, **kwargs):
        FakeStream.calls.append(('violations', kwargs['include_details']))
        return FakeStream.violations


def sync_bg(function, success, failure):
    try:
        result = function()
    except Exception as exc:
        failure(exc)
        return
    success(result)


class AgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        cookies = os.path.join(self.root, 'src.json')
        with open(cookies, 'w') as file:
            json.dump([{'name': 'sessionid', 'value': 'abc'}], file)
        self.store = AccountStore(self.root)
        self.account = self.store.create(label='A', cookies_source=cookies)
        self.store.update(self.account['id'], proxy_port=19400)
        self.store.save_profile(self.account['id'], {'device_type': 'pc', 'devices': {'pc': {
            'device_id': '111', 'install_id': '222'}}})
        FakeStream.calls, FakeStream.heartbeat_error, FakeStream.end_error, FakeStream.violations = [], None, None, {}
        FakeStream.reuse, self.invalidated = [], []
        self.preferred = []
        self.server = FakeServer()
        self.exited = []
        self.remote_ends = []
        self.agent = sa.StreamAgent(self.account['id'], self.store, self.deps(), self.server,
                                    on_exit=lambda: self.exited.append(True))
        self.addCleanup(self.agent.deleteLater)
        self.agent._bg = sync_bg
        self.agent.on_remote_end = lambda room_id, message: self.remote_ends.append((room_id, message))
        patcher = patch.object(self.agent, '_launch_one', side_effect=self.fake_launch)
        patcher.start()
        self.addCleanup(patcher.stop)

    def deps(self):
        def pick(port):
            self.preferred.append(port)
            return port
        return sa.AgentDeps(
            stream_factory=lambda cookies_path, device_type, device_profile, pc_profile=None: FakeStream(),
            bundled_ffmpeg_path=lambda: 'ffmpeg', pick_local_proxy_port=pick, runtime_logs_dir=lambda: self.root,
            app_executable_path=lambda: 'app.exe', runtime_base_dir=lambda: self.root, is_packaged_app=lambda: False,
            mask_stream_url=lambda value: value.split('?')[0] + '?...' if '?' in value else value,
            safe_log_tail=lambda path: '', read_proxy_error=lambda path: None,
            is_already_ended_error=lambda error: 'has ended' in str(error),
            is_room_is_living_payload=lambda payload: bool(payload and payload.get('living')),
            rapidapi_key=lambda: '', anchor=SimpleNamespace(DEFAULT=0, PREPARE=1, LIVING=2, PAUSE=3, FINISH=4),
            proxy=SimpleNamespace(DEFAULT_PORT=19350, APP_NAME='live', STREAM_KEY='obs', LISTEN_TIMEOUT_SECONDS=120,
                                  LOG_NAME='ffmpeg_proxy.log', PORTRAIT_DEFAULT_PORT=19351, PORTRAIT_APP_NAME='live',
                                  PORTRAIT_STREAM_KEY='portrait', PORTRAIT_LOG_NAME='ffmpeg_proxy_portrait.log'),
            app_version='1.2.3', invalidate_heartbeat_signature=lambda: self.invalidated.append(True))

    def fake_launch(self, spec, ffmpeg_path, role, port, target, resolution, app_name, stream_key, *rest):
        return sa._Proxy(role, FakeProcess(), None, '', '', '', port, app_name, stream_key)

    def request(self, command, **args):
        out = []
        self.agent.handle(command, args, lambda result=None, error=None: out.append((result, error)))
        self.assertEqual(len(out), 1)
        return out[0]

    def start(self, **overrides):
        args = {'room_id': '1001', 'stream_id': '2002', 'anchor_id': '3003', 'priority_region': 'US',
                'stream_url': SECRET_URL, 'multi_stream_url': '', 'share_url': 'https://tiktok/x',
                'dual_layout': False}
        args.update(overrides)
        return self.request('start', **args)

    def test_hello_and_status(self):
        result, error = self.request('hello')
        self.assertEqual((result['protocol'], result['account_id'], result['app_version']),
                         (1, self.account['id'], '1.2.3'))
        self.assertEqual(self.request('status')[0]['state'], 'idle')
        self.assertEqual(self.request('nope'), (None, 'Unknown command'))

    def test_invalid_start_arguments_are_refused(self):
        for overrides in ({'room_id': 'abc'}, {'stream_id': ''}, {'stream_url': 'http://x'},
                          {'dual_layout': True, 'multi_stream_url': SECRET_URL, 'stream_url': SECRET_URL},
                          {'dual_layout': True, 'multi_stream_url': ''}):
            result, error = self.start(**overrides)
            self.assertIsNone(result, overrides)
            self.assertTrue(error, overrides)
        self.assertEqual(self.agent.state, 'idle')

    def test_start_goes_live_with_obs_endpoint_and_first_heartbeat(self):
        result, error = self.start()
        self.assertIsNone(error)
        self.assertEqual(result['state'], 'live')
        self.assertEqual([(o['name'], o['port']) for o in result['obs']], [('primary', 19400)])
        self.assertEqual(self.preferred, [19400])
        self.assertTrue(self.agent._timers['heartbeat'].isActive())
        self.assertEqual(FakeStream.calls[0], ('heartbeat', 1))
        self.assertEqual((result['device_id'], result['install_id']), ('111', '222'))
        self.assertIn('state', self.server.names())

    def test_violation_monitor_polls_every_minute(self):  # spec 002 D5: halves RapidAPI calls
        self.start()
        self.assertEqual(self.agent._timers['safety'].interval(), 60_000)
        self.assertTrue(self.agent._timers['safety'].isActive())

    def test_heartbeat_passes_profile_signature_reuse_and_invalidates_on_error(self):  # spec 002 D2/D3
        self.start()
        self.assertEqual(FakeStream.reuse, [0])  # missing key -> off
        self.request('end')
        profile = self.store.load_profile(self.account['id'])
        for value, expected in ((30, 30), (45, 0)):
            self.store.save_profile(self.account['id'], {**profile, 'heartbeat_signature_reuse_seconds': value})
            FakeStream.reuse = []
            self.start()
            self.assertEqual(FakeStream.reuse, [expected])
            self.request('end')
        self.store.save_profile(self.account['id'], {**profile, 'device_type': 'mobile',
                                                     'heartbeat_signature_reuse_seconds': 60})
        self.assertEqual(self.agent._load_context().signature_reuse_seconds, 0)  # PC only
        self.store.save_profile(self.account['id'], {**profile, 'heartbeat_signature_reuse_seconds': 30})
        self.start()
        self.assertEqual(self.invalidated, [])
        FakeStream.heartbeat_error = 'boom'
        self.agent._send_heartbeat()
        self.assertEqual(self.invalidated, [True])

    def test_dual_layout_uses_two_consecutive_ports(self):
        result, error = self.start(dual_layout=True, multi_stream_url=SECOND_URL)
        self.assertIsNone(error)
        self.assertEqual([(o['name'], o['port']) for o in result['obs']], [('landscape', 19400), ('portrait', 19401)])
        self.assertEqual(self.preferred, [19400, 19401])

    def test_dual_layout_pushes_landscape_to_the_multi_stream_url_and_portrait_to_the_stream_url(self):
        targets = {}
        self.agent._launch_one.side_effect = lambda spec, ffmpeg, role, port, target, *rest: (
            targets.setdefault(role, target), sa._Proxy(role, FakeProcess(), None, '', '', '', port, 'live', 'k'))[1]
        result, error = self.start(dual_layout=True, multi_stream_url=SECOND_URL)
        self.assertIsNone(error)
        self.assertEqual(targets, {'landscape': SECOND_URL, 'portrait': SECRET_URL})

    def test_second_start_while_live_is_refused(self):
        self.start()
        self.assertEqual(self.start(), (None, 'Already live'))

    def test_start_failure_reports_error_without_leaking_url(self):
        with patch.object(self.agent, '_launch_one', side_effect=RuntimeError(f'cannot push to {SECRET_URL}')), \
             self.assertLogs('stream_agent', level='INFO') as captured:
            result, error = self.start()
        self.assertIsNone(result)
        self.assertEqual(self.agent.state, 'stopped_error')
        self.assertNotIn('SECRETSIGN', '\n'.join(captured.output))
        self.assertNotIn('SECRETSIGN', error)
        self.assertNotIn('SECRETSIGN', self.agent.snapshot()['last_error'])

    def test_dead_proxy_event_does_not_leak_the_signed_url(self):
        self.agent.deps.safe_log_tail = lambda path: f'Output #0, flv, to {SECRET_URL}'
        self.start()
        self.agent._proxies[0].process.code = 1
        self.agent._check_proxy_health()
        payloads = [str(data) for name, data in self.server.events if name == 'proxy_error']
        self.assertTrue(payloads)
        self.assertNotIn('SECRETSIGN', ''.join(payloads))
        self.assertNotIn('SECRETSIGN', self.agent.snapshot()['last_error'])

    def test_heartbeat_keeps_running_while_end_waits_for_the_network(self):
        self.start()
        held = []
        self.agent._bg = lambda function, success, failure: held.append((function, success, failure))
        self.agent.handle('end', {}, lambda result=None, error=None: None)
        self.assertEqual(self.agent._pending, 'end')
        FakeStream.calls.clear()
        self.agent._send_heartbeat()
        held[-1][0]()
        self.assertEqual(FakeStream.calls, [('heartbeat', 1)])

    def test_late_end_callback_does_not_clear_the_flags_of_a_newer_live(self):
        self.start()
        held = []
        self.agent._bg = lambda function, success, failure: held.append((function, success, failure))
        self.agent.handle('end', {}, lambda result=None, error=None: None)
        self.agent._finish_live('gone', remote=True)  # live closed while End was still on the wire
        self.agent._bg = sync_bg
        self.start()
        self.agent._pending = 'pause'
        held[0][1](True)  # the old End finally answers
        self.assertEqual(self.agent._pending, 'pause')
        self.assertEqual(self.agent.state, 'live')

    def test_failed_second_proxy_reaps_the_first(self):
        reaped, calls = [], []

        def launch(spec, ffmpeg_path, role, port, *rest):
            calls.append(role)
            if len(calls) == 2:
                raise RuntimeError('portrait failed')
            return sa._Proxy(role, FakeProcess(), None, '', '', '', port, 'live', 'obs')

        with patch.object(self.agent, '_launch_one', side_effect=launch), \
             patch.object(self.agent, '_reap', side_effect=reaped.append):
            result, error = self.start(dual_layout=True, multi_stream_url=SECOND_URL)
        self.assertIsNone(result)
        self.assertEqual(calls, ['landscape', 'portrait'])
        self.assertEqual([[p.role for p in group] for group in reaped], [['landscape']])
        self.assertEqual(self.agent.state, 'stopped_error')

    def test_violation_checks_stop_when_the_live_ends(self):
        self.start()
        self.assertTrue(self.agent._timers['safety'].isActive())
        self.request('end')
        self.assertFalse(self.agent._timers['safety'].isActive())

    def test_three_already_ended_heartbeats_end_the_live_remotely(self):
        self.start()
        FakeStream.heartbeat_error = 'The live has ended'
        for _ in range(3):
            self.agent._send_heartbeat()
        self.assertEqual(self.agent.state, 'lingering')
        self.assertEqual(len(self.remote_ends), 1)
        self.assertEqual(self.remote_ends[0][0], '1001')
        self.assertIn('ended_remotely', self.server.names())
        self.assertFalse(self.agent._timers['heartbeat'].isActive())

    def test_other_heartbeat_errors_reset_the_counter(self):
        self.start()
        for message in ('The live has ended', 'The live has ended', 'network down', 'The live has ended'):
            FakeStream.heartbeat_error = message
            self.agent._send_heartbeat()
        self.assertEqual(self.agent.state, 'live')

    def test_end_lingers_without_remote_notification(self):
        self.start()
        result, error = self.request('end')
        self.assertIsNone(error)
        self.assertEqual(result['state'], 'lingering')
        self.assertEqual(self.remote_ends, [])
        self.assertNotIn('ended_remotely', self.server.names())
        self.assertEqual(self.request('end'), (None, 'Cannot end while lingering'))

    def test_end_treats_already_ended_as_success(self):
        self.start()
        FakeStream.end_error = 'The live has ended'
        self.assertEqual(self.request('end')[0]['state'], 'lingering')

    def test_end_failure_keeps_the_live_and_returns_error(self):
        self.start()
        FakeStream.end_error = 'network down'
        result, error = self.request('end')
        self.assertEqual((result, error), (None, 'network down'))
        self.assertEqual(self.agent.state, 'live')
        self.assertEqual(self.agent._pending, '')

    def test_pause_and_resume_change_the_heartbeat_status(self):
        self.start()
        self.assertEqual(self.request('pause')[0]['state'], 'paused')
        self.assertEqual(self.request('pause')[1], 'Cannot pause while paused')
        FakeStream.calls.clear()
        self.agent._send_heartbeat()
        self.assertEqual(FakeStream.calls, [('heartbeat', 3)])
        self.assertEqual(self.request('resume')[0]['state'], 'live')
        FakeStream.calls.clear()
        self.agent._send_heartbeat()
        self.assertEqual(FakeStream.calls, [('heartbeat', 2)])

    def test_new_start_is_allowed_while_lingering(self):
        self.start()
        self.request('end')
        self.assertEqual(self.start()[0]['state'], 'live')
        self.assertFalse(self.agent._timers['exit'].isActive())

    def test_shutdown_refused_while_live_and_exits_when_lingering(self):
        self.start()
        self.assertEqual(self.request('shutdown')[1], 'Cannot shut down while live')
        self.request('end')
        self.assertEqual(self.request('shutdown'), ({}, None))
        QTest.qWait(50)
        self.assertEqual(self.exited, [True])
        self.assertTrue(self.server.closed)

    def test_agent_exits_when_no_start_arrives_in_time(self):
        self.agent.IDLE_EXIT_MS = 40
        self.agent.begin()
        QTest.qWait(200)
        self.assertEqual(self.exited, [True])

    def test_lingering_agent_exits_after_the_linger_period(self):
        self.agent.LINGER_EXIT_MS = 40
        self.start()
        self.request('end')
        QTest.qWait(200)
        self.assertEqual(self.exited, [True])

    def test_dead_proxy_ends_the_live_and_reports_error(self):
        self.start()
        self.agent._proxies[0].process.code = 1
        self.agent._check_proxy_health()
        self.assertEqual(self.agent.state, 'lingering')
        self.assertIn('proxy_error', self.server.names())
        self.assertEqual(len(self.remote_ends), 1)

    def test_proxy_command_points_at_the_account_profile(self):
        self.start()
        self.agent.deps.runtime_base_dir = lambda: os.getcwd()  # where Libs/ffmpeg_sei_proxy.py lives
        spec = SimpleNamespace(ctx=self.agent._ctx, anchor_id='3003', room_id='1001')
        command = self.agent._proxy_command(spec, 'ffmpeg', 'rtmp://in', 'rtmp://out', 'sei.log', '1920x1080')
        self.assertEqual(command[command.index('--config-path') + 1], self.store.profile_path(self.account['id']))

    def test_push_proxy_reaches_the_child_by_env_never_argv_or_log(self):  # spec 005 3.5
        self.start()
        self.agent.deps.runtime_base_dir = lambda: os.getcwd()
        seen = {}

        def fake_popen(command, **kwargs):
            seen.update(command=command, env=kwargs['env'])
            raise OSError('stop before spawning')

        for net, expected in (('1.2.3.4:8080:u:secretpw', 'http://u:secretpw@1.2.3.4:8080'), ('', None)):
            with self.subTest(net=net), patch.dict(self.agent._ctx.account, net_proxy=net), \
                    patch.dict(os.environ, TTSKG_PUSH_PROXY='http://stale'), \
                    patch.object(sa.subprocess, 'Popen', side_effect=fake_popen), self.assertRaises(OSError):
                spec = SimpleNamespace(ctx=self.agent._ctx, anchor_id='3003', room_id='1001')
                sa.StreamAgent._launch_one(self.agent, spec, 'ffmpeg', 'primary', 19500, 'rtmp://out',
                                           '1920x1080', 'live', 'obs', 'ffmpeg_proxy.log', 'sei.log')
            self.assertEqual(seen['env'].get('TTSKG_PUSH_PROXY'), expected)
            self.assertNotIn('secretpw', ' '.join(seen['command']))
            for log in Path(self.agent.deps.runtime_logs_dir()).glob('ffmpeg_proxy*.log'):
                self.assertNotIn('secretpw', log.read_text(encoding='utf-8'))

    def test_invalid_push_proxy_fails_closed(self):
        self.start()
        self.agent.deps.runtime_base_dir = lambda: os.getcwd()
        spec = SimpleNamespace(ctx=self.agent._ctx, anchor_id='3003', room_id='1001')
        with patch.dict(self.agent._ctx.account, net_proxy='garbage:u:secretpw'), \
                patch.object(sa.subprocess, 'Popen') as popen, self.assertRaises(ValueError) as raised:
            sa.StreamAgent._launch_one(self.agent, spec, 'ffmpeg', 'primary', 19500, 'rtmp://out',
                                       '1920x1080', 'live', 'obs', 'ffmpeg_proxy.log', 'sei.log')
        popen.assert_not_called()
        self.assertNotIn('secretpw', str(raised.exception))

    def test_bare_ffmpeg_fallback_refuses_an_account_with_a_proxy(self):
        self.start()
        self.agent.deps.runtime_base_dir = lambda: self.root  # no Libs/ffmpeg_sei_proxy.py here
        spec = SimpleNamespace(ctx=self.agent._ctx, anchor_id='3003', room_id='1001')
        with patch.dict(self.agent._ctx.account, net_proxy='1.2.3.4:8080'), self.assertRaises(RuntimeError):
            self.agent._proxy_command(spec, 'ffmpeg', 'rtmp://in', 'rtmp://out', 'sei.log', '1920x1080')
        with patch.dict(self.agent._ctx.account, net_proxy=''):
            self.assertEqual(self.agent._proxy_command(spec, 'ffmpeg', 'rtmp://in', 'rtmp://out', 'sei.log',
                                                       '1920x1080')[0], 'ffmpeg')

    def test_proxy_start_disk_error_keeps_neutral_context_and_the_cause(self):
        disk_error = OSError(errno.ENOSPC, 'No space left on device')
        with patch.object(self.agent, '_launch_one', side_effect=disk_error):
            result, error = self.start()
        self.assertIsNone(result)
        self.assertIn('[Errno 28] No space left on device', error)
        self.assertEqual(self.agent.state, 'stopped_error')
        self.assertEqual(self.agent.snapshot()['obs'], [])

    def test_proxy_health_reports_process_and_log_without_guessing_a_signer_failure(self):
        self.agent.deps.safe_log_tail = lambda path: '[Errno 28] No space left on device'
        self.start()
        self.agent._proxies[0].process.code = 1
        self.agent._check_proxy_health()
        message = next(data['message'] for name, data in self.server.events if name == 'proxy_error')
        self.assertIn('FFmpeg proxy stopped with code 1', message)
        self.assertIn('Proxy log:', message)
        self.assertIn('No space left on device', message)

    def test_failure_recovers_the_typed_cause_and_never_classifies_log_text(self):
        report = os.path.join(self.root, 'child-error.json')
        write_proxy_error(report, HostedSignerError('anything', kind=SignerFailureKind.QUOTA, status_code=429))
        self.agent.deps.read_proxy_error = read_proxy_error
        proxy = sa._Proxy('primary', FakeProcess(1), None, '', '', report, 19400, 'live', 'obs')
        self.assertEqual(hosted_signer_failure(self.agent._failure(proxy, 'Proxy exited')).kind, SignerFailureKind.QUOTA)
        no_report = sa._Proxy('primary', FakeProcess(1), None, '', '', '', 19400, 'live', 'obs')
        self.assertIsNone(hosted_signer_failure(self.agent._failure(no_report, 'RapidAPI signer HTTP 429')))

    def test_actual_proxy_child_transfers_type_without_reading_words(self):
        self.agent.deps.read_proxy_error = read_proxy_error
        self.agent.deps.runtime_base_dir = lambda: os.getcwd()
        self.agent.deps.safe_log_tail = lambda path: ''
        for is_api in (True, False):
            constructor = ("HostedSignerError('unrelated wording', kind=SignerFailureKind.QUOTA)" if is_api else
                           "RuntimeError('RapidAPI signer HTTP 429: quota exhausted')")
            script = ("import sys; from Libs.error_reporting import *; "
                      f"write_proxy_error(sys.argv[-1], {constructor}); sys.exit(1)")
            command = [sys.executable, '-c', script, '--output-url', 'fixture']
            with patch.object(self.agent, '_proxy_command', return_value=command),                  patch.object(self.agent, '_wait_for_listener', side_effect=lambda proxy: proxy.process.wait(5) and False),                  self.assertRaises(RuntimeError) as raised:
                sa.StreamAgent._launch_one(self.agent, SimpleNamespace(ctx=SimpleNamespace(account={})), 'ffmpeg',
                                           'primary', 19500, 'rtmp://out', '1920x1080',
                                           'live', 'obs', 'ffmpeg_proxy.log', 'sei.log')
            cause = hosted_signer_failure(raised.exception)
            self.assertEqual(cause.kind if cause else '', SignerFailureKind.QUOTA if is_api else '')
            for thread in self.agent._cleanup_threads:  # reaping happens off the Qt thread
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
            self.assertFalse(list(Path(self.root).glob('*.error.json')))

    def test_proxy_shutdown_is_detached_from_the_qt_thread_and_waits_off_thread(self):
        release = threading.Event()
        self.addCleanup(release.set)
        process, log = Mock(), Mock()
        process.poll.return_value = None
        process.wait.side_effect = lambda *args, **kwargs: release.wait(3)
        thread = self.agent._reap([sa._Proxy('primary', process, log, '', '', '', 19400, 'live', 'obs')])
        QTest.qWait(50)  # the caller is not blocked while the child is still exiting
        self.assertTrue(thread.is_alive())
        log.close.assert_not_called()
        release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        log.close.assert_called_once()

    def test_violation_monitor_broadcasts_new_violations_and_alternates_details(self):
        self.start()
        FakeStream.calls.clear()
        hooked = []
        self.agent.on_safety_result = hooked.append
        FakeStream.violations = {'status': 'Restricted', 'active_violation_count': 1,
                                 'active_violation_ids': ['v1'], 'active_violation_summaries': ['Bad thing']}
        self.agent._poll_safety()
        self.agent._poll_safety()
        self.assertEqual([c for c in FakeStream.calls if c[0] == 'violations'],
                         [('violations', True), ('violations', False)])
        events = [e for e in self.server.events if e[0] == 'violation']
        self.assertEqual(events, [('violation', {'items': ['Bad thing']})])
        self.assertEqual(self.agent.snapshot()['safety']['status'], 'Restricted')
        self.assertEqual(len(hooked), 2)

    def test_snapshot_is_plain_json(self):
        self.start()
        json.dumps(self.agent.snapshot())


class RunAgentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.deps = SimpleNamespace(runtime_logs_dir=lambda: self.root)
        for target in ('Libs.stream_agent._redirect_output', 'Libs.stream_agent.hold_running_mutex'):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target, value in (('Libs.stream_agent.default_lock_dir', os.path.join(self.root, 'locks')),
                              ('Libs.stream_agent.user_data_dir', self.root)):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_missing_data_dir_returns_4(self):
        with patch('Libs.stream_agent.data_dir_available', return_value=(False, 'X:/')):
            self.assertEqual(sa.run_agent('abc', self.deps), 4)

    def test_running_agent_holds_lock_so_second_one_returns_3(self):
        lock = AccountLock(os.path.join(self.root, 'locks'), 'abc')
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.assertEqual(sa.run_agent('abc', self.deps), 3)

    def test_unknown_account_returns_2_and_releases_lock(self):
        self.assertEqual(sa.run_agent('abc', self.deps), 2)
        self.assertFalse(AccountLock.is_locked_elsewhere(os.path.join(self.root, 'locks'), 'abc'))


if __name__ == '__main__':
    unittest.main()
