import os
import threading
import time
import unittest
import uuid

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtTest import QTest

from Libs import agent_protocol as proto
from Libs.agent_protocol import JsonLineClient, JsonLineServer


def wait_until(predicate, ms=3000):
    deadline = time.monotonic() + ms / 1000
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(10)
    return bool(predicate())


class ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.name = f"tt-test-{uuid.uuid4().hex}"
        self.calls = []
        self.pending_replies = []
        self.server = JsonLineServer(self.name, self.handle)
        self.assertTrue(self.server.start())
        self.addCleanup(self.server.close)
        self.client = JsonLineClient(self.name)
        self.assertTrue(self.client.connect_to_server(2000))
        self.addCleanup(self.client.close)

    def handle(self, cmd, args, reply):
        self.calls.append((cmd, args))
        if cmd == 'echo':
            reply({'args': args})
        elif cmd == 'later':
            self.pending_replies.append(reply)
        elif cmd == 'fail':
            reply(error='boom')
        elif cmd == 'badresult':
            reply({'x': {1, 2}})
        elif cmd == 'raise':
            raise RuntimeError('handler bug')
        elif cmd == 'sub':
            self.server.subscribe(reply.connection)
            reply({})
        else:
            reply(error='unknown')

    def call(self, cmd, args=None, timeout=2000):
        out = []
        self.client.request(cmd, args or {}, timeout, lambda result, error: out.append((result, error)))
        self.assertTrue(wait_until(lambda: out, timeout + 1000))
        return out[0]

    def raw_socket(self):
        raw = QLocalSocket()
        raw.connectToServer(self.name)
        self.assertTrue(raw.waitForConnected(2000))
        self.addCleanup(raw.abort)
        return raw

    def test_names_use_user_tag(self):
        self.assertEqual(len(proto.user_tag()), 8)
        self.assertTrue(proto.agent_server_name('abc').endswith('-abc'))
        self.assertNotEqual(proto.panel_server_name(), proto.agent_server_name('abc'))

    def test_request_and_response_are_matched_by_id(self):
        results = {}
        for key in ('a', 'b', 'c'):
            self.client.request('echo', {'k': key}, 2000, lambda r, e, key=key: results.update({key: (r, e)}))
        self.assertTrue(wait_until(lambda: len(results) == 3))
        self.assertEqual(results['b'], ({'args': {'k': 'b'}}, None))

    def test_handler_may_reply_later_and_errors_are_returned(self):
        out = []
        self.client.request('later', {}, 2000, lambda r, e: out.append((r, e)))
        self.assertTrue(wait_until(lambda: self.pending_replies))
        self.assertEqual(out, [])
        self.pending_replies[0]({'done': True})
        self.assertTrue(wait_until(lambda: out))
        self.assertEqual(out[0], ({'done': True}, None))
        self.assertEqual(self.call('fail'), (None, 'boom'))

    def test_handler_exception_becomes_error_and_server_survives(self):
        self.assertEqual(self.call('raise'), (None, 'Internal error'))
        self.assertEqual(self.call('echo', {'x': 1})[0], {'args': {'x': 1}})

    def test_invalid_request_shapes_get_error_without_calling_handler(self):
        raw = self.raw_socket()
        for line in (b'{"id":5,"args":{}}\n', b'{"id":6,"cmd":"echo","args":[1]}\n', b'{"id":7,"cmd":"","args":{}}\n'):
            raw.write(line)
        raw.flush()
        received = bytearray()

        def done():
            raw.waitForReadyRead(10)
            received.extend(bytes(raw.readAll()))
            return received.count(b'\n') >= 3

        self.assertTrue(wait_until(done))
        self.assertEqual(received.count(b'"ok":false'), 3)
        self.assertEqual(self.calls, [])

    def test_broadcast_reaches_only_subscribed_connections(self):
        other = JsonLineClient(self.name)
        self.assertTrue(other.connect_to_server(2000))
        self.addCleanup(other.close)
        mine, theirs = [], []
        self.client.event_received.connect(lambda name, data: mine.append((name, data)))
        other.event_received.connect(lambda name, data: theirs.append((name, data)))
        self.assertEqual(self.call('sub'), ({}, None))
        self.server.broadcast('state', {'n': 1})
        self.assertTrue(wait_until(lambda: mine))
        QTest.qWait(100)
        self.assertEqual(mine, [('state', {'n': 1})])
        self.assertEqual(theirs, [])

    def test_non_json_line_closes_that_connection_only(self):
        raw = self.raw_socket()
        raw.write(b'this is not json\n')
        raw.flush()
        self.assertTrue(wait_until(lambda: raw.state() == QLocalSocket.UnconnectedState))
        self.assertEqual(self.call('echo', {'ok': 1})[0], {'args': {'ok': 1}})

    def test_oversized_line_closes_connection(self):
        raw = self.raw_socket()
        chunk = b'x' * 65536
        for _ in range(proto.MAX_LINE_BYTES // len(chunk) + 2):
            raw.write(chunk)
            QTest.qWait(20)  # let the server drain the pipe
            if raw.state() != QLocalSocket.ConnectedState:
                break
        self.assertTrue(wait_until(lambda: raw.state() == QLocalSocket.UnconnectedState))
        self.assertEqual(self.call('echo')[1], None)

    def test_request_times_out(self):
        self.assertEqual(self.call('later', timeout=100), (None, 'Timed out'))

    def test_server_close_disconnects_client_and_fails_pending_requests(self):
        out, signals = [], []
        self.client.disconnected.connect(lambda: signals.append(True))
        self.client.request('later', {}, 5000, lambda r, e: out.append((r, e)))
        self.assertTrue(wait_until(lambda: self.pending_replies))
        self.server.close()
        self.assertTrue(wait_until(lambda: out and signals))
        self.assertEqual(out[0], (None, 'Disconnected'))
        late = []
        self.client.request('echo', {}, 1000, lambda r, e: late.append((r, e)))
        self.assertTrue(wait_until(lambda: late))
        self.assertEqual(late[0], (None, 'Disconnected'))

    def test_send_once_blocking_from_another_thread(self):
        box = []
        worker = threading.Thread(target=lambda: box.append(proto.send_once(self.name, 'echo', {'v': 2}, 3000)))
        worker.start()
        self.assertTrue(wait_until(lambda: box, 4000))
        worker.join()
        self.assertEqual(box[0], ({'args': {'v': 2}}, None))
        self.assertEqual(proto.send_once(f"tt-missing-{uuid.uuid4().hex}", 'echo', {}, 200), (None, 'Not running'))

    def test_running_mutex_is_idempotent(self):
        proto.hold_running_mutex()
        first = proto._mutex_handle
        proto.hold_running_mutex()
        self.assertEqual(proto._mutex_handle, first)
        if os.name == 'nt':
            self.assertTrue(first)

    def test_deeply_nested_json_closes_connection_without_raising(self):
        raw = self.raw_socket()
        raw.write(b'[' * 100000 + b'\n')
        raw.flush()
        self.assertTrue(wait_until(lambda: raw.state() == QLocalSocket.UnconnectedState))
        self.assertEqual(self.call('echo', {'ok': 1})[0], {'args': {'ok': 1}})

    def test_unserializable_result_becomes_internal_error(self):
        self.assertEqual(self.call('badresult'), (None, 'Internal error'))


if __name__ == '__main__':
    unittest.main()
