"""Panel side of the panel/agent link (spec 001, 3.4 "Khởi động agent" and 3.7).

``AgentHub`` finds the background agents that are running (their ``locks/<id>.lock`` is held),
keeps one pipe connection to each, mirrors their state and starts a new agent on demand.
"""
import os
import sys

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from Libs.accounts import AccountLock, AccountStoreError
from Libs.agent_protocol import PROTOCOL_VERSION, JsonLineClient, agent_server_name
from Libs.app_paths import is_frozen_build

ACTIVE_STATES = ("starting", "live", "paused")  # losing the agent in these states is an error
LIVE_STATES = ("live", "paused")
NOT_RUNNING = "Background stream process is not running."
NOT_STARTED = "Background stream process did not start."


def _default_spawn(account_id):
    """Start ``--agent --account <id>`` detached so it outlives the panel."""
    script = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    if is_frozen_build():
        program, args = (script if os.path.exists(script) else sys.executable), []
    else:
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        program, args = (pythonw if os.path.exists(pythonw) else sys.executable), [script]
    return QProcess.startDetached(program, [*args, "--agent", "--account", account_id])


class AgentHub(QObject):
    agent_state_changed = Signal(str, dict)  # account id, snapshot ({} once the agent is gone)
    agent_event = Signal(str, str, dict)     # account id, event name, data
    agent_lost = Signal(str, dict)           # account id, last snapshot: the agent died mid-live

    POLL_MS = 5000
    CONNECT_RETRY_MS = 200
    ENSURE_TIMEOUT_MS = 15000
    CONNECT_TIMEOUT_MS = 300
    START_TIMEOUT_MS = 90000
    COMMAND_TIMEOUT_MS = 30000

    def __init__(self, store, lock_dir, spawn=None, parent=None):
        super().__init__(parent)
        self.store, self.lock_dir = store, lock_dir
        self._spawn = spawn or _default_spawn
        self._clients = {}    # account id -> JsonLineClient (handshake may still be running)
        self._ready = set()   # ids whose hello/subscribe/status finished
        self._snapshots = {}
        self._outdated = set()
        self._closing = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.poll)

    def start(self):
        self.poll()
        self._timer.start(self.POLL_MS)

    def close(self):
        """Panel is quitting: drop the pipes without reporting the agents (they keep running) as lost."""
        self._closing = True
        self._timer.stop()
        for client in list(self._clients.values()):
            client.close()

    # -- queries ----------------------------------------------------------------
    def snapshot(self, account_id):
        snapshot = self._snapshots.get(account_id)
        return dict(snapshot) if snapshot is not None else None

    def live_accounts(self):
        return [key for key, snap in self._snapshots.items() if snap.get("state") in LIVE_STATES]

    def any_running(self):
        return any(AccountLock.is_locked_elsewhere(self.lock_dir, account_id) for account_id in self._account_ids())

    def _account_ids(self):
        try:
            return [account["id"] for account in self.store.load()]
        except AccountStoreError:
            return []

    # -- connection -------------------------------------------------------------
    def poll(self):
        if self._closing:
            return
        for account_id in self._account_ids():
            if account_id not in self._clients and AccountLock.is_locked_elsewhere(self.lock_dir, account_id):
                self._connect(account_id)

    def _connect(self, account_id):
        client = JsonLineClient(agent_server_name(account_id), self)
        if not client.connect_to_server(self.CONNECT_TIMEOUT_MS):
            client.deleteLater()
            return
        self._clients[account_id] = client
        client.event_received.connect(lambda name, data: self._on_event(account_id, client, name, data))
        client.disconnected.connect(lambda: self._on_disconnected(account_id, client))
        client.request("hello", {}, self.COMMAND_TIMEOUT_MS,
                       lambda result, error: self._on_hello(account_id, client, result, error))

    def _on_hello(self, account_id, client, result, error):
        if self._clients.get(account_id) is not client:
            return
        if error is not None:
            client.close()
            return
        if result.get("protocol") != PROTOCOL_VERSION:
            self._outdated.add(account_id)
        client.request("subscribe", {}, self.COMMAND_TIMEOUT_MS,
                       lambda _, err: client.close() if err is not None else None)
        client.request("status", {}, self.COMMAND_TIMEOUT_MS,
                       lambda status, err: self._on_status(account_id, client, status, err))

    def _on_status(self, account_id, client, status, error):
        if self._clients.get(account_id) is not client:
            return
        if error is not None:
            client.close()
            return
        self._ready.add(account_id)
        self._store_snapshot(account_id, status)

    def _store_snapshot(self, account_id, snapshot):
        snapshot = dict(snapshot)
        if account_id in self._outdated:
            snapshot["outdated"] = True
        self._snapshots[account_id] = snapshot
        self.agent_state_changed.emit(account_id, dict(snapshot))

    def _on_event(self, account_id, client, name, data):
        if self._clients.get(account_id) is not client:
            return
        if name == "state":
            self._store_snapshot(account_id, data)
        else:
            self.agent_event.emit(account_id, name, data)

    def _on_disconnected(self, account_id, client):
        if self._clients.get(account_id) is not client:
            return
        del self._clients[account_id]
        self._ready.discard(account_id)
        self._outdated.discard(account_id)
        last = self._snapshots.pop(account_id, None)
        client.deleteLater()
        if self._closing:
            return
        if last is not None and last.get("state") in ACTIVE_STATES:
            self.agent_lost.emit(account_id, last)
        self.agent_state_changed.emit(account_id, {})

    # -- commands ---------------------------------------------------------------
    def ensure_agent(self, account_id, callback):
        """``callback(ok, error)``: immediately when connected, otherwise after spawning and connecting."""
        if account_id in self._ready:
            callback(True, None)
            return
        running = account_id in self._clients or AccountLock.is_locked_elsewhere(self.lock_dir, account_id)
        if not running and self._spawn(account_id) is False:  # an agent already holds the lock: just connect
            callback(False, NOT_STARTED)
            return
        self._wait_for_agent(account_id, callback, self.ENSURE_TIMEOUT_MS)

    def _wait_for_agent(self, account_id, callback, remaining_ms):
        if self._closing:
            callback(False, NOT_STARTED)
            return
        if account_id in self._ready:
            callback(True, None)
            return
        if remaining_ms <= 0:
            callback(False, NOT_STARTED)
            return
        if account_id not in self._clients:
            self._connect(account_id)
        QTimer.singleShot(self.CONNECT_RETRY_MS, lambda: self._wait_for_agent(
            account_id, callback, remaining_ms - self.CONNECT_RETRY_MS))

    def send(self, account_id, cmd, args=None, timeout_ms=None, callback=None):
        """``callback(result, error)``; ``timeout_ms`` defaults to 90s for ``start`` and 30s otherwise."""
        callback = callback or (lambda *_: None)
        client = self._clients.get(account_id)
        if client is None or not client.is_connected():
            callback(None, NOT_RUNNING)
            return
        if timeout_ms is None:
            timeout_ms = self.START_TIMEOUT_MS if cmd == "start" else self.COMMAND_TIMEOUT_MS
        client.request(cmd, args or {}, timeout_ms, callback)
