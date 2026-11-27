import json
import os
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from Libs import agent_client
from Libs.accounts import AccountLock, AccountStore
from Libs.agent_client import AgentHub
from Libs.agent_protocol import PROTOCOL_VERSION, JsonLineServer


def wait_until(predicate, ms=3000):
    deadline = time.monotonic() + ms / 1000
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(10)
    return bool(predicate())


class FakeAgent:
    """A JsonLineServer that behaves like the real agent for hello/subscribe/status."""

    def __init__(self, name, state='idle', protocol=PROTOCOL_VERSION):
        self.state, self.protocol, self.commands = state, protocol, []
        self.server = JsonLineServer(name, self.handle)
        assert self.server.start()

    def snapshot(self):
        return {'protocol': self.protocol, 'state': self.state, 'account_id': 'x'}

    def handle(self, cmd, args, reply):
        self.commands.append(cmd)
        if cmd == 'hello':
            reply({'protocol': self.protocol, 'app_version': '1', 'account_id': 'x', 'pid': 1})
        elif cmd == 'subscribe':
            self.server.subscribe(reply.connection)
            reply({})
        elif cmd == 'status':
            reply(self.snapshot())
        else:
            reply({'echo': cmd, 'args': args})

    def set_state(self, state):
        self.state = state
        self.server.broadcast('state', self.snapshot())


class HubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.lock_dir = os.path.join(self.root, 'locks')
        cookies = os.path.join(self.root, 'src.json')
        with open(cookies, 'w') as file:
            json.dump([{'name': 'sessionid', 'value': 'abc'}], file)
        self.store = AccountStore(self.root)
        self.account_id = self.store.create(label='A', cookies_source=cookies)['id']
        self.pipe_prefix = uuid.uuid4().hex
        patcher = patch.object(agent_client, 'agent_server_name', lambda account_id: f'tt-{self.pipe_prefix}-{account_id}')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.spawned = []
        self.hub = AgentHub(self.store, self.lock_dir, spawn=self.spawn)
        self.addCleanup(self.hub.close)
        self.states, self.events, self.lost = [], [], []
        self.hub.agent_state_changed.connect(lambda account_id, snap: self.states.append((account_id, snap)))
        self.hub.agent_event.connect(lambda account_id, name, data: self.events.append((account_id, name, data)))
        self.hub.agent_lost.connect(lambda account_id, snap: self.lost.append((account_id, snap)))
        self.agents = []

    def spawn(self, account_id):
        self.spawned.append(account_id)
        return True

    def start_agent(self, **kwargs):
        agent = FakeAgent(f'tt-{self.pipe_prefix}-{self.account_id}', **kwargs)
        self.addCleanup(agent.server.close)
        lock = AccountLock(self.lock_dir, self.account_id)
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.agents.append(agent)
        return agent

    def test_poll_connects_to_a_locked_account_and_mirrors_its_state(self):
        agent = self.start_agent(state='live')
        self.assertIsNone(self.hub.snapshot(self.account_id))
        self.hub.poll()
        self.assertTrue(wait_until(lambda: self.hub.snapshot(self.account_id)))
        self.assertEqual(self.hub.snapshot(self.account_id)['state'], 'live')
        self.assertEqual(self.hub.live_accounts(), [self.account_id])
        agent.set_state('paused')
        self.assertTrue(wait_until(lambda: self.hub.snapshot(self.account_id)['state'] == 'paused'))
        self.assertTrue(self.hub.any_running())

    def test_poll_ignores_accounts_without_an_agent(self):
        self.hub.poll()
        QTest.qWait(50)
        self.assertEqual(self.hub.live_accounts(), [])
        self.assertFalse(self.hub.any_running())

    def test_non_state_events_are_forwarded(self):
        agent = self.start_agent()
        self.hub.poll()
        self.assertTrue(wait_until(lambda: self.hub.snapshot(self.account_id)))
        agent.server.broadcast('violation', {'items': ['x']})
        self.assertTrue(wait_until(lambda: self.events))
        self.assertEqual(self.events[0], (self.account_id, 'violation', {'items': ['x']}))

    def test_losing_the_agent_while_live_emits_agent_lost_once(self):
        agent = self.start_agent(state='live')
        self.hub.poll()
        self.assertTrue(wait_until(lambda: self.hub.live_accounts()))
        agent.server.close()
        self.assertTrue(wait_until(lambda: self.lost))
        self.assertEqual(self.lost[0][0], self.account_id)
        self.assertEqual(self.lost[0][1]['state'], 'live')
        self.assertIsNone(self.hub.snapshot(self.account_id))
        self.assertEqual(self.states[-1], (self.account_id, {}))
        QTest.qWait(50)
        self.assertEqual(len(self.lost), 1)

    def test_closing_the_hub_does_not_report_running_agents_as_lost(self):
        self.start_agent(state='live')
        self.hub.poll()
        self.assertTrue(wait_until(lambda: self.hub.live_accounts()))
        self.hub.close()
        QTest.qWait(200)
        self.assertEqual(self.lost, [])
        self.hub.poll()  # a closed hub never reconnects
        QTest.qWait(50)
        self.assertEqual(self.hub._clients, {})

    def test_ensure_agent_stops_waiting_once_the_hub_is_closed(self):
        results = []
        self.hub.ensure_agent(self.account_id, lambda ok, error: results.append((ok, error)))
        self.hub.close()
        self.assertTrue(wait_until(lambda: results))
        self.assertEqual(results, [(False, 'Background stream process did not start.')])

    def test_losing_an_idle_agent_is_not_an_error(self):
        agent = self.start_agent(state='lingering')
        self.hub.poll()
        self.assertTrue(wait_until(lambda: self.hub.snapshot(self.account_id)))
        agent.server.close()
        self.assertTrue(wait_until(lambda: self.hub.snapshot(self.account_id) is None))
        self.assertEqual(self.lost, [])

    def test_ensure_agent_spawns_then_connects(self):
        results = []

        def spawn(account_id):
            self.spawned.append(account_id)
            self.start_agent()
            return True

        self.hub._spawn = spawn
        self.hub.ensure_agent(self.account_id, lambda ok, error: results.append((ok, error)))
        self.assertTrue(wait_until(lambda: results))
        self.assertEqual(results, [(True, None)])
        self.assertEqual(self.spawned, [self.account_id])
        results.clear()
        self.hub.ensure_agent(self.account_id, lambda ok, error: results.append((ok, error)))
        self.assertEqual(results, [(True, None)])  # already connected: immediate, no second spawn
        self.assertEqual(self.spawned, [self.account_id])

    def test_ensure_agent_does_not_spawn_when_an_agent_already_holds_the_lock(self):
        self.start_agent()
        results = []
        self.hub.ensure_agent(self.account_id, lambda ok, error: results.append((ok, error)))
        self.assertTrue(wait_until(lambda: results))
        self.assertEqual((results, self.spawned), ([(True, None)], []))

    def test_ensure_agent_times_out_when_the_agent_never_appears(self):
        self.hub.ENSURE_TIMEOUT_MS = 400
        results = []
        self.hub.ensure_agent(self.account_id, lambda ok, error: results.append((ok, error)))
        self.assertTrue(wait_until(lambda: results))
        self.assertEqual(results, [(False, 'Background stream process did not start.')])

    def test_ensure_agent_reports_a_spawn_failure_at_once(self):
        self.hub._spawn = lambda account_id: False
        results = []
        self.hub.ensure_agent(self.account_id, lambda ok, error: results.append((ok, error)))
        self.assertEqual(results, [(False, 'Background stream process did not start.')])

    def test_send_without_connection_fails_at_once(self):
        results = []
        self.hub.send(self.account_id, 'end', {}, None, lambda result, error: results.append((result, error)))
        self.assertEqual(results, [(None, 'Background stream process is not running.')])

    def test_send_reaches_the_agent_and_uses_default_timeouts(self):
        self.start_agent()
        self.hub.poll()
        self.assertTrue(wait_until(lambda: self.hub.snapshot(self.account_id)))
        results = []
        self.hub.send(self.account_id, 'pause', {'k': 1}, None, lambda result, error: results.append((result, error)))
        self.assertTrue(wait_until(lambda: results))
        self.assertEqual(results[0], ({'echo': 'pause', 'args': {'k': 1}}, None))
        with patch.object(self.hub._clients[self.account_id], 'request') as request:
            self.hub.send(self.account_id, 'start', {})
            self.hub.send(self.account_id, 'end', {})
        self.assertEqual([call.args[2] for call in request.call_args_list], [90000, 30000])

    def test_other_protocol_version_is_flagged_outdated(self):
        self.start_agent(protocol=PROTOCOL_VERSION + 1)
        self.hub.poll()
        self.assertTrue(wait_until(lambda: self.hub.snapshot(self.account_id)))
        self.assertTrue(self.hub.snapshot(self.account_id)['outdated'])

    def test_default_spawn_picks_pythonw_next_to_the_interpreter_when_running_from_source(self):
        with patch.object(agent_client, 'is_frozen_build', return_value=False), \
             patch.object(agent_client.QProcess, 'startDetached', return_value=True) as start, \
             patch.object(agent_client.sys, 'argv', ['app.py']):
            self.assertTrue(agent_client._default_spawn('abc'))
        program, args = start.call_args.args
        self.assertEqual(args[-3:], ['--agent', '--account', 'abc'])
        self.assertTrue(os.path.isabs(args[0]) and args[0].endswith('app.py'))
        self.assertTrue(os.path.basename(program).lower() in ('pythonw.exe', os.path.basename(agent_client.sys.executable).lower()))


if __name__ == '__main__':
    unittest.main()
