"""Execute generator workflows synchronously only in deterministic unit tests."""
from Libs.gui_tasks import Work


def drive_workflow(workflow):
    result, error = None, None
    while True:
        try:
            work = workflow.throw(error) if error is not None else workflow.send(result)
        except StopIteration as done:
            return done.value
        assert isinstance(work, Work)
        try:
            result, error = work.run(), None
        except Exception as exc:
            result, error = None, exc


def wait_until(predicate, seconds=3):
    import time
    from PySide6.QtTest import QTest
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(10)
    if not predicate():
        raise AssertionError('Qt operation did not complete')


class AgentStub:
    """Plays the account's background agent behind ``window.agent_hub`` (no pipe, no process).

    ``errors`` maps a command to the error text the agent would answer with; ``ensure_error`` fails
    ``ensure_agent``; ``hold`` keeps answers pending until ``release()`` is called.
    """

    def __init__(self, window, ensure_error=None, errors=None, hold=False):
        self.window, self.ensure_error, self.errors, self.hold = window, ensure_error, dict(errors or {}), hold
        self.calls, self.pending, self.current = [], [], None
        self.account_id = window.account_id
        hub = window.agent_hub
        hub.ensure_agent, hub.send, hub.snapshot = self.ensure_agent, self.send, self.snapshot

    def snapshot(self, account_id):
        return dict(self.current) if self.current and account_id == self.account_id else None

    def set_state(self, state, **fields):
        base = {'state': state, 'room_id': '100', 'stream_id': '200', 'anchor_id': '300', 'priority_region': 'US',
                'share_url': '', 'dual_layout': False,
                'obs': [{'name': 'primary', 'server_url': 'rtmp://127.0.0.1:19350/live', 'stream_key': 'obs', 'port': 19350}]}
        self.current = {**base, **fields}
        return self.current

    def ensure_agent(self, account_id, callback):
        self.calls.append(('ensure', account_id))
        self._answer(lambda: callback(self.ensure_error is None, self.ensure_error))

    def send(self, account_id, cmd, args=None, timeout_ms=None, callback=None):
        self.calls.append((cmd, args))
        if cmd in self.errors:
            result, error = None, self.errors[cmd]
        else:
            result, error = self._apply(cmd, args or {}), None
        self._answer(lambda: callback(result, error))

    def _apply(self, cmd, args):
        if cmd == 'start':
            obs = [{'name': 'landscape', 'server_url': 'rtmp://127.0.0.1:19350/live', 'stream_key': 'obs', 'port': 19350},
                   {'name': 'portrait', 'server_url': 'rtmp://127.0.0.1:19351/live', 'stream_key': 'portrait', 'port': 19351}] \
                if args.get('dual_layout') else None
            fields = {k: args[k] for k in ('room_id', 'stream_id', 'anchor_id', 'priority_region', 'share_url', 'dual_layout') if k in args}
            return self.set_state('live', **fields, **({'obs': obs} if obs else {}))
        state = {'pause': 'paused', 'resume': 'live', 'end': 'lingering'}.get(cmd)
        if state:
            self.current = {**(self.current or {}), 'state': state}
        return dict(self.current or {})

    def _answer(self, answer):
        if self.hold:
            self.pending.append(answer)
        else:
            answer()

    def release(self):
        self.hold = False
        pending, self.pending = self.pending, []
        for answer in pending:
            answer()

    def commands(self):
        return [call[0] for call in self.calls]
