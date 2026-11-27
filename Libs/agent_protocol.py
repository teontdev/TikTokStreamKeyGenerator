"""JSON-lines protocol over a local named pipe, shared by the panel and the stream agents.

Every message is one UTF-8 JSON object ended by ``\\n`` (spec 001, 3.6)::

    request   {"id": 1, "cmd": "status", "args": {}}
    response  {"id": 1, "ok": true, "result": {...}}  |  {"id": 1, "ok": false, "error": "..."}
    event     {"event": "state", "data": {...}}        (only to subscribed connections)

The peer is untrusted input: a malformed line only closes that connection or yields
``ok: false``; nothing in here raises into the Qt event loop.
"""
import getpass
import hashlib
import json
import sys
import time
import traceback

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

PROTOCOL_VERSION = 1
MAX_LINE_BYTES = 1 << 20
MUTEX_NAME = "TikTokStreamKeyGenerator.Running"

_mutex_handle = None


def user_tag():
    return hashlib.sha1(getpass.getuser().encode("utf-8")).hexdigest()[:8]


def panel_server_name():
    return f"TikTokStreamKeyGenerator-panel-{user_tag()}"


def agent_server_name(account_id):
    return f"TikTokStreamKeyGenerator-agent-{user_tag()}-{account_id}"


def hold_running_mutex():
    """Create the named mutex the installer checks (D17). Windows only; held until exit."""
    global _mutex_handle
    if sys.platform != "win32" or _mutex_handle is not None:
        return
    import ctypes
    _mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)


def _encode(message):
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def _decode_object(line):
    """Return the JSON object in ``line`` or None when it is not a JSON object."""
    try:
        message = json.loads(bytes(line).decode("utf-8"))
    except (ValueError, RecursionError):  # RecursionError: absurdly nested JSON from a hostile peer
        return None
    return message if isinstance(message, dict) else None


def _report(where):
    print(f"agent_protocol: unhandled error in {where}:\n{traceback.format_exc()}", file=sys.stderr)


class _LineBuffer:
    """Collect socket bytes into complete lines; ``overflow`` flags a line over the limit."""

    def __init__(self):
        self._data = bytearray()
        self.overflow = False

    def feed(self, chunk):
        if self.overflow:
            return []
        self._data += bytes(chunk)
        lines = []
        while True:
            index = self._data.find(b"\n")
            if index < 0:
                break
            if index > MAX_LINE_BYTES:
                self.overflow = True
                return []
            lines.append(bytes(self._data[:index]))
            del self._data[:index + 1]
        if len(self._data) > MAX_LINE_BYTES:
            self.overflow = True
            return []
        return lines


class JsonLineServer(QObject):
    """Listen on a named pipe. ``handler(cmd, args, reply)`` may call ``reply`` later."""

    def __init__(self, name, handler, parent=None):
        super().__init__(parent)
        self.name = name
        self._handler = handler
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.UserAccessOption)
        self._server.newConnection.connect(self._on_new_connection)
        self._buffers = {}
        self._subscribed = set()

    def start(self):
        QLocalServer.removeServer(self.name)  # clears a pipe left behind by a dead process
        return self._server.listen(self.name)

    def close(self):
        self._server.close()
        for socket in list(self._buffers):
            socket.disconnectFromServer()

    def subscribe(self, socket):
        if socket in self._buffers:
            self._subscribed.add(socket)

    def broadcast(self, event, data=None):
        payload = _encode({"event": event, "data": data if data is not None else {}})
        for socket in list(self._subscribed):
            self._write(socket, payload)

    def _on_new_connection(self):
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            self._buffers[socket] = _LineBuffer()
            socket.readyRead.connect(lambda s=socket: self._on_ready_read(s))
            socket.disconnected.connect(lambda s=socket: self._forget(s))

    def _forget(self, socket):
        self._buffers.pop(socket, None)
        self._subscribed.discard(socket)
        try:
            socket.deleteLater()
        except RuntimeError:  # C++ socket already destroyed together with the server
            pass

    def _write(self, socket, payload):
        if socket in self._buffers and socket.state() == QLocalSocket.ConnectedState:
            socket.write(payload)

    def _on_ready_read(self, socket):
        buffer = self._buffers.get(socket)
        if buffer is None:
            return
        for line in buffer.feed(socket.readAll()):
            if not line.strip():
                continue
            message = _decode_object(line)
            if message is None:
                socket.disconnectFromServer()
                return
            self._dispatch(socket, message)
        if buffer.overflow:
            socket.disconnectFromServer()

    def _dispatch(self, socket, message):
        request_id = message.get("id")
        if not isinstance(request_id, int) or isinstance(request_id, bool):
            request_id = None
        answered = []

        def reply(result=None, error=None):
            if answered:
                return
            answered.append(True)
            try:
                if error is not None:
                    response = {"id": request_id, "ok": False, "error": str(error)}
                else:
                    response = {"id": request_id, "ok": True, "result": result if result is not None else {}}
                payload = _encode(response)
            except (TypeError, ValueError):  # result not JSON-serializable
                _report("reply")
                payload = _encode({"id": request_id, "ok": False, "error": "Internal error"})
            self._write(socket, payload)

        cmd, args = message.get("cmd"), message.get("args", {})
        if not isinstance(cmd, str) or not cmd or not isinstance(args, dict):
            reply(error="Invalid request")
            return
        reply.connection = socket  # pass to subscribe() to receive broadcast events
        try:
            self._handler(cmd, args, reply)
        except Exception:
            _report(f"handler for {cmd!r}")
            reply(error="Internal error")


class JsonLineClient(QObject):
    event_received = Signal(str, dict)
    disconnected = Signal()

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.name = name
        self._socket = QLocalSocket(self)
        self._socket.readyRead.connect(self._on_ready_read)
        self._socket.disconnected.connect(self._on_disconnected)
        self._buffer = _LineBuffer()
        self._pending = {}
        self._next_id = 1

    def connect_to_server(self, timeout_ms=1000):
        if self._socket.state() == QLocalSocket.ConnectedState:
            return True
        self._socket.abort()
        self._buffer = _LineBuffer()
        self._socket.connectToServer(self.name)
        return self._socket.waitForConnected(timeout_ms)

    def is_connected(self):
        return self._socket.state() == QLocalSocket.ConnectedState

    def close(self):
        self._socket.disconnectFromServer()

    def request(self, cmd, args, timeout_ms, callback):
        """Send a request; ``callback(result, error)`` is called exactly once, always later."""
        if not self.is_connected():
            QTimer.singleShot(0, lambda: self._call(callback, None, "Disconnected"))
            return
        request_id = self._next_id
        self._next_id += 1
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._finish(request_id, None, "Timed out"))
        self._pending[request_id] = (callback, timer)
        timer.start(timeout_ms)
        self._socket.write(_encode({"id": request_id, "cmd": cmd, "args": args or {}}))

    @staticmethod
    def _call(callback, result, error):
        try:
            callback(result, error)
        except Exception:
            _report("request callback")

    def _finish(self, request_id, result, error):
        entry = self._pending.pop(request_id, None)
        if entry is None:
            return
        callback, timer = entry
        timer.stop()
        timer.deleteLater()
        self._call(callback, result, error)

    def _on_ready_read(self):
        for line in self._buffer.feed(self._socket.readAll()):
            message = _decode_object(line) if line.strip() else None
            if message is None:
                continue
            if isinstance(message.get("event"), str):
                data = message.get("data")
                self.event_received.emit(message["event"], data if isinstance(data, dict) else {})
            elif isinstance(message.get("id"), int) and not isinstance(message.get("id"), bool):
                if message.get("ok") is True:
                    result = message.get("result")
                    self._finish(message["id"], result if isinstance(result, dict) else {}, None)
                else:
                    self._finish(message["id"], None, str(message.get("error") or "Request failed"))
        if self._buffer.overflow:
            self._socket.abort()

    def _on_disconnected(self):
        for request_id in list(self._pending):
            self._finish(request_id, None, "Disconnected")
        self.disconnected.emit()


def send_once(name, cmd, args=None, timeout_ms=3000):
    """Blocking one-shot request. Only for ``main()`` start-up checks and tests."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(timeout_ms):
        return None, "Not running"
    socket.write(_encode({"id": 1, "cmd": cmd, "args": args or {}}))
    socket.waitForBytesWritten(timeout_ms)  # False just means nothing was left to flush
    if socket.state() != QLocalSocket.ConnectedState:
        return None, "Disconnected"
    buffer, deadline = _LineBuffer(), time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if not socket.bytesAvailable() and not socket.waitForReadyRead(50):
            if socket.state() != QLocalSocket.ConnectedState:
                return None, "Disconnected"
            continue
        for line in buffer.feed(socket.readAll()):
            message = _decode_object(line)
            if message and message.get("id") == 1:
                socket.disconnectFromServer()
                if message.get("ok") is True:
                    result = message.get("result")
                    return (result if isinstance(result, dict) else {}), None
                return None, str(message.get("error") or "Request failed")
        if buffer.overflow:
            break
    socket.abort()
    return None, "Timed out"
