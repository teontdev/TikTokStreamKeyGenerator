"""Background agent that owns one account's live stream (spec 001, 3.4-3.6).

The agent holds the local SEI proxies, the anchor heartbeat, pause/resume/end and the
violation monitor. It has no UI and never imports the main module: everything it needs
from there arrives through ``AgentDeps`` (D18).
"""
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QObject, QTimer

from Libs.accounts import AccountLock, AccountStore, default_lock_dir, heartbeat_signature_reuse_seconds
from Libs.agent_protocol import PROTOCOL_VERSION, JsonLineServer, agent_server_name, hold_running_mutex
from Libs.app_paths import config_path, data_dir_available, user_data_dir
from Libs.client_profiles import device_records, mobile_record_defaults, normalize_device_type
from Libs.error_reporting import OperationError
from Libs.gui_tasks import BackgroundTask, Work, reap_processes
from Libs.mobile_dual_layout import distinct_push_urls
from Libs import net_proxy

log = logging.getLogger("stream_agent")

EXIT_OK, EXIT_NO_ACCOUNT, EXIT_LOCKED, EXIT_NO_DATA_DIR = 0, 2, 3, 4
LIVE_STATES = ("live", "paused")
_URL = re.compile(r"rtmps?://[^\s\"']+")
_DIGITS = re.compile(r"[0-9]+")


@dataclass
class AgentDeps:
    stream_factory: Callable[..., Any]       # (cookies_path, device_type, device_profile, pc_profile=None) -> Stream
    bundled_ffmpeg_path: Callable[[], str]
    pick_local_proxy_port: Callable[[int], int]
    runtime_logs_dir: Callable[[], str]
    app_executable_path: Callable[[], str]
    runtime_base_dir: Callable[[], str]
    is_packaged_app: Callable[[], bool]
    mask_stream_url: Callable[[str], str]
    safe_log_tail: Callable[..., str]
    read_proxy_error: Callable[[str], Any]
    is_already_ended_error: Callable[[Any], bool]
    is_room_is_living_payload: Callable[[Any], bool]
    rapidapi_key: Callable[[], str]
    anchor: Any                              # DEFAULT / PREPARE / LIVING / PAUSE / FINISH
    proxy: Any                               # DEFAULT_PORT, APP_NAME, STREAM_KEY, LISTEN_TIMEOUT_SECONDS, LOG_NAME, PORTRAIT_*
    app_version: str = ""
    invalidate_heartbeat_signature: Callable[[], None] = lambda: None


@dataclass
class _Proxy:
    role: str
    process: Any
    log_file: Any
    log_path: str
    sei_log_path: str
    report_path: str
    port: int
    app_name: str
    stream_key: str


def _with_suffix(name, account_id):
    base, ext = os.path.splitext(name)
    return f"{base}_{account_id}{ext}"


def _mask(text):
    """Cut every rtmp(s) URL at its query string so signed push URLs never reach a log."""
    return _URL.sub(lambda m: m.group(0).split("?", 1)[0] + ("?..." if "?" in m.group(0) else ""), str(text))


class StreamAgent(QObject):
    IDLE_EXIT_MS = 120_000
    # Sir: post-live violations are checked by hand; only stay long enough for the end reply/Telegram send
    LINGER_EXIT_MS = 15_000
    HEARTBEAT_MS = 5_000
    HEALTH_MS = 3_000
    SAFETY_MS = 60_000  # spec 002 D5: each poll costs 2-4 RapidAPI requests
    LISTENER_TIMEOUT_SECONDS = 25

    def __init__(self, account_id, store, deps, server, on_exit=None, parent=None):
        super().__init__(parent)
        self.account_id, self.store, self.deps, self.server = account_id, store, deps, server
        self._on_exit = on_exit or QCoreApplication.quit
        self.on_safety_result = lambda safety: None  # replaced by TelegramAlerts in run_agent
        self.on_remote_end = lambda room_id, message: None  # replaced by TelegramAlerts in run_agent
        self.state = "idle"
        self._session = self._blank_session()
        self._safety = {"status": "OK", "active_violation_count": 0, "history_violation_count": None}
        self._violation_ids = set()
        self._last_room = ("", "")  # (room_id, priority_region) of the last live: D12 keeps checking violations
        self._ctx = None            # device/cookies context read when `start` arrives
        self._proxies = []
        self._cleanup_threads = []
        self._generation = 0        # bumped whenever a live session starts or ends
        self._ping_status = deps.anchor.PREPARE
        self._heartbeat_errors = 0
        self._heartbeat_in_flight = False
        self._pending = ""
        self._safety_in_flight = False
        self._safety_ticks = 0
        self._exiting = False
        self._timers = {}
        self._make_timer("heartbeat", self.HEARTBEAT_MS, self._send_heartbeat)
        self._make_timer("health", self.HEALTH_MS, self._check_proxy_health)
        self._make_timer("safety", self.SAFETY_MS, self._poll_safety)
        self._make_timer("exit", 0, lambda: self.exit_agent("timer"), single_shot=True)

    # -- plumbing ---------------------------------------------------------
    def _make_timer(self, name, interval, callback, single_shot=False):
        timer = QTimer(self)
        timer.setSingleShot(single_shot)
        timer.setInterval(interval)
        timer.timeout.connect(callback)
        self._timers[name] = timer

    def _bg(self, function, success, failure):
        BackgroundTask(self, Work(function), success, failure).start()

    def _log(self, message, *args):
        log.info(_mask(message % args if args else message))

    @staticmethod
    def _blank_session():
        return {"room_id": "", "stream_id": "", "anchor_id": "", "priority_region": "", "stream_url": "",
                "multi_stream_url": "", "share_url": "", "dual_layout": False, "obs": [], "started_at": "",
                "last_error": "", "heartbeat_ok_at": ""}

    def snapshot(self):
        ctx = self._ctx
        return {"protocol": PROTOCOL_VERSION, "account_id": self.account_id, "state": self.state,
                **self._session, "obs": [dict(entry) for entry in self._session["obs"]],
                "device_type": ctx.device_type if ctx else "", "device_id": ctx.device_id if ctx else "",
                "install_id": ctx.install_id if ctx else "", "safety": dict(self._safety)}

    def _set_state(self, state):
        self.state = state
        self.server.broadcast("state", self.snapshot())

    def begin(self):
        """Arm the "no start received" exit timer."""
        self._arm_exit(self.IDLE_EXIT_MS)

    def _arm_exit(self, milliseconds):
        self._timers["exit"].start(milliseconds)

    # -- commands ---------------------------------------------------------
    def handle(self, cmd, args, reply):
        method = getattr(self, "cmd_" + cmd, None) if re.fullmatch(r"[a-z_]+", cmd) else None
        if method is None:
            reply(error="Unknown command")
            return
        method(args, reply)

    def cmd_hello(self, args, reply):
        reply({"protocol": PROTOCOL_VERSION, "app_version": self.deps.app_version,
               "account_id": self.account_id, "pid": os.getpid()})

    def cmd_status(self, args, reply):
        reply(self.snapshot())

    def cmd_subscribe(self, args, reply):
        self.server.subscribe(getattr(reply, "connection", None))
        reply({})

    def cmd_shutdown(self, args, reply):
        if self.state in LIVE_STATES or self.state == "starting":
            reply(error="Cannot shut down while live")
            return
        reply({})
        QTimer.singleShot(0, lambda: self.exit_agent("shutdown"))

    def _validate_start(self, args):
        fields = {key: str(args.get(key) or "") for key in ("room_id", "stream_id", "anchor_id", "priority_region",
                                                           "stream_url", "multi_stream_url", "share_url")}
        for key in ("room_id", "stream_id"):
            if not _DIGITS.fullmatch(fields[key]):
                return None, f"{key} must be a numeric string"
        if fields["anchor_id"] and not _DIGITS.fullmatch(fields["anchor_id"]):
            return None, "anchor_id must be a numeric string"
        dual = bool(args.get("dual_layout"))
        for key in ("stream_url", "multi_stream_url"):
            value = fields[key]
            if (key == "stream_url" or dual or value) and not value.startswith(("rtmp://", "rtmps://")):
                return None, f"{key} must start with rtmp:// or rtmps://"
        if dual and not distinct_push_urls(fields["stream_url"], fields["multi_stream_url"]):
            return None, "Dual layout needs two distinct push URLs"
        fields["dual_layout"] = dual
        return fields, ""

    def _load_context(self):
        account = self.store.get(self.account_id)
        if account is None:
            raise RuntimeError("Unknown account")
        cookies_path = self.store.cookies_path(account)
        if not os.path.isfile(cookies_path):
            raise RuntimeError("Cookies JSON file not found")
        profile = self.store.load_profile(self.account_id)
        device_type = normalize_device_type(profile.get("device_type"))
        records = device_records(profile)
        record = records.get(device_type, {})
        if device_type == "mobile":
            record = mobile_record_defaults(record)
        return SimpleNamespace(account=account, cookies_path=cookies_path, device_type=device_type, record=record,
                               pc_profile=records.get("pc"), device_id=str(record.get("device_id") or ""),
                               install_id=str(record.get("install_id") or ""),
                               signature_reuse_seconds=heartbeat_signature_reuse_seconds(  # spec 002: PC only
                                   profile.get("heartbeat_signature_reuse_seconds")) if device_type == "pc" else 0)

    def cmd_start(self, args, reply):
        if self.state in ("starting", "live", "paused"):
            reply(error="Already live")
            return
        fields, problem = self._validate_start(args)
        if fields is None:
            reply(error=problem)
            return
        try:
            ctx = self._load_context()
        except (RuntimeError, OSError, ValueError, TypeError) as exc:
            reply(error=str(exc))
            return
        self._timers["exit"].stop()
        self._ctx = ctx
        self._generation += 1
        generation = self._generation
        self._session = {**self._blank_session(), **fields}
        self._violation_ids = set()
        self._set_state("starting")
        self._log("start requested: room %s dual=%s", fields["room_id"], fields["dual_layout"])
        reuse = ctx.signature_reuse_seconds
        self._log("heartbeat signature reuse: %s", f"{reuse}s" if reuse else "off")
        spec = SimpleNamespace(ctx=ctx, **fields)

        def done(proxies):
            if generation != self._generation:
                self._reap(proxies)
                reply(error="Start was cancelled")
                return
            self._proxies = proxies
            self._session["obs"] = [{"name": p.role, "server_url": f"rtmp://127.0.0.1:{p.port}/{p.app_name}",
                                     "stream_key": p.stream_key, "port": p.port} for p in proxies]
            self._session["started_at"] = datetime.now().isoformat(timespec="seconds")
            self._ping_status = self.deps.anchor.PREPARE
            self._heartbeat_errors = 0
            self._timers["heartbeat"].start()
            self._timers["health"].start()
            self._ensure_safety_monitor()
            self._set_state("live")
            self._send_heartbeat()
            reply(self.snapshot())

        def failed(error):
            self._session["last_error"] = _mask(str(error))
            self._set_state("stopped_error")
            self._arm_exit(self.IDLE_EXIT_MS)
            self._log("start failed: %s", error)
            reply(error=_mask(str(error)))

        self._bg(lambda: self._launch_proxies(spec), done, failed)

    def cmd_pause(self, args, reply):
        self._transition(reply, expected="live", label="pause", target="paused", ping=self.deps.anchor.PAUSE,
                         call=lambda stream, kw: stream.pauseStream(**kw))

    def cmd_resume(self, args, reply):
        self._transition(reply, expected="paused", label="resume", target="live", ping=self.deps.anchor.LIVING,
                         call=lambda stream, kw: stream.resumePausedStream(**kw))

    def _transition(self, reply, *, expected, label, target, ping, call):
        if self.state != expected:
            reply(error=f"Cannot {label} while {self.state}")
            return
        if self._pending:
            reply(error="Another operation is in progress")
            return
        self._pending = label
        generation = self._generation

        ctx, session = self._ctx, dict(self._session)

        def worker():
            with self._new_stream(ctx, session) as stream:
                call(stream, self._api_kwargs(ctx, session))

        def done(_):
            if generation != self._generation:
                reply(error="The live has already ended")
                return
            self._pending = ""
            self._heartbeat_errors = 0
            self._ping_status = ping
            self._set_state(target)
            reply(self.snapshot())

        def failed(error):
            if generation == self._generation:
                self._pending = ""
            self._log("%s failed: %s", label, error)
            if label == "resume" and self.deps.is_already_ended_error(error):
                self._finish_live(f"Resume failed because TikTok says this LIVE has already ended: {_mask(str(error))}",
                                  remote=True)
            reply(error=_mask(str(error)))

        self._bg(worker, done, failed)

    def cmd_end(self, args, reply):
        if self.state not in LIVE_STATES:
            reply(error=f"Cannot end while {self.state}")
            return
        if self._pending:
            reply(error="Another operation is in progress")
            return
        self._pending = "end"
        generation = self._generation

        ctx, session = self._ctx, dict(self._session)

        def worker():
            with self._new_stream(ctx, session) as stream:
                return stream.endStream(**self._api_kwargs(ctx, session))

        def finished():
            if generation == self._generation:
                self._pending = ""
                self._finish_live("")
            reply(self.snapshot())

        def failed(error):
            if self.deps.is_already_ended_error(error):
                finished()  # TikTok already closed it: same outcome as a successful end
                return
            if generation == self._generation:
                self._pending = ""
            self._log("end failed: %s", error)
            reply(error=_mask(str(error)))

        self._bg(worker, lambda _: finished(), failed)

    # -- TikTok API helpers ------------------------------------------------
    def _new_stream(self, ctx=None, session=None):
        ctx, session = ctx or self._ctx, session or self._session
        stream = self.deps.stream_factory(ctx.cookies_path, ctx.device_type, ctx.record, pc_profile=ctx.pc_profile)
        for attribute, key in (("roomId", "room_id"), ("streamId", "stream_id"), ("ownerUserId", "anchor_id"),
                               ("streamUrl", "stream_url"), ("multiStreamUrl", "multi_stream_url")):
            setattr(stream, attribute, session[key])
        return stream

    def _api_kwargs(self, ctx=None, session=None):
        ctx, session = ctx or self._ctx, session or self._session
        return {"device_id": ctx.device_id, "install_id": ctx.install_id,
                "priority_region": session["priority_region"], "room_id": session["room_id"],
                "stream_id": session["stream_id"]}

    # -- heartbeat --------------------------------------------------------
    def _send_heartbeat(self):
        if self._heartbeat_in_flight or self.state not in LIVE_STATES:
            return
        anchor = self.deps.anchor
        status = anchor.PAUSE if self.state == "paused" else self._ping_status
        if status in (anchor.DEFAULT, anchor.FINISH):
            return
        if self._pending in ("pause", "resume"):
            return  # those calls are heartbeats themselves; only a slow End must not stall the pings
        self._heartbeat_in_flight = True
        generation, kwargs = self._generation, self._api_kwargs()
        ctx, session = self._ctx, dict(self._session)

        def worker():
            with self._new_stream(ctx, session) as stream:
                return stream.anchorHeartbeat(status, action="Anchor heartbeat",
                                              signature_reuse_seconds=ctx.signature_reuse_seconds, **kwargs)

        self._bg(worker, lambda payload: self._on_heartbeat(generation, status, payload, None),
                 lambda error: self._on_heartbeat(generation, status, None, error))

    def _on_heartbeat(self, generation, status, payload, error):
        if generation != self._generation or self.state not in LIVE_STATES:
            return
        self._heartbeat_in_flight = False
        if error is None:
            self._heartbeat_errors = 0
            self._session["heartbeat_ok_at"] = datetime.now().isoformat(timespec="seconds")
            anchor = self.deps.anchor
            if (status == anchor.PREPARE and self._ping_status == anchor.PREPARE
                    and self.deps.is_room_is_living_payload(payload)):
                self._ping_status = anchor.LIVING
            return
        self.deps.invalidate_heartbeat_signature()  # also covers errors raised outside anchorHeartbeat
        self._log("heartbeat failed: %s", error)
        if self.deps.is_already_ended_error(error):
            self._heartbeat_errors += 1
            if self._heartbeat_errors >= 3:
                self._finish_live("TikTok reports that this LIVE has already ended.", remote=True)
        else:
            self._heartbeat_errors = 0

    # -- proxies ----------------------------------------------------------
    def _proxy_command(self, spec, ffmpeg_path, local_url, target_url, sei_log_path, resolution):
        ctx, deps = spec.ctx, self.deps
        aid = ctx.record.get("aid", "1233" if ctx.device_type == "mobile" else "8311")
        args = ["--ffmpeg", ffmpeg_path, "--listen-url", local_url, "--output-url", target_url,
                "--uid", spec.anchor_id, "--device-id", ctx.device_id, "--room-id", spec.room_id,
                "--aid", str(aid), "--device-type", ctx.device_type,
                "--config-path", self.store.profile_path(self.account_id), "--fps", "60",
                "--resolution", resolution, "--timeout", str(deps.proxy.LISTEN_TIMEOUT_SECONDS),
                "--log", sei_log_path]
        if deps.is_packaged_app():
            return [deps.app_executable_path(), "--sei-proxy", *args]
        sei_proxy = os.path.join(deps.runtime_base_dir(), "Libs", "ffmpeg_sei_proxy.py")
        if os.path.exists(sei_proxy):
            return [sys.executable, sei_proxy, *args]
        if ctx.account.get("net_proxy"):  # spec 005 D4: bare ffmpeg cannot use the proxy tunnel; never push direct
            raise RuntimeError("This account uses a proxy, but the SEI proxy helper is missing.")
        return [ffmpeg_path, "-hide_banner", "-loglevel", "info", "-rtmp_listen", "1", "-timeout",
                str(deps.proxy.LISTEN_TIMEOUT_SECONDS), "-i", local_url, "-map", "0:v:0", "-map", "0:a:0?",
                "-c", "copy", "-map_metadata", "-1", "-f", "flv", target_url]

    def _launch_proxies(self, spec):
        """Worker thread: start the listener(s) and return once every local listener is ready."""
        for thread in self._cleanup_threads:
            thread.join()
        self._cleanup_threads = []
        ffmpeg_path = self.deps.bundled_ffmpeg_path()
        proxy, account_port = self.deps.proxy, spec.ctx.account.get("proxy_port")
        main_port = account_port if isinstance(account_port, int) else proxy.DEFAULT_PORT
        portrait_port = main_port + 1 if isinstance(account_port, int) else proxy.PORTRAIT_DEFAULT_PORT
        plans = [("landscape" if spec.dual_layout else "primary", main_port,
                  spec.multi_stream_url if spec.dual_layout else spec.stream_url, "1920x1080",
                  proxy.APP_NAME, proxy.STREAM_KEY, proxy.LOG_NAME, "ffmpeg_proxy_sei.log")]
        if spec.dual_layout:
            plans.append(("portrait", portrait_port, spec.stream_url, "1080x1920", proxy.PORTRAIT_APP_NAME,
                          proxy.PORTRAIT_STREAM_KEY, proxy.PORTRAIT_LOG_NAME, "ffmpeg_proxy_portrait_sei.log"))
        launched = []
        try:
            for role, preferred, target, resolution, app_name, stream_key, log_name, sei_name in plans:
                port = self.deps.pick_local_proxy_port(preferred)
                if launched and port == launched[0].port:  # never share a port with the first listener
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                        sock.bind(("127.0.0.1", 0))
                        port = int(sock.getsockname()[1])
                launched.append(self._launch_one(spec, ffmpeg_path, role, port, target, resolution, app_name,
                                                 stream_key, log_name, sei_name))
        except BaseException:
            self._reap(launched)
            raise
        return launched

    def _launch_one(self, spec, ffmpeg_path, role, port, target, resolution, app_name, stream_key, log_name, sei_name):
        deps, logs = self.deps, self.deps.runtime_logs_dir()
        log_path = os.path.join(logs, _with_suffix(log_name, self.account_id))
        sei_log_path = os.path.join(logs, _with_suffix(sei_name, self.account_id))
        local_url = f"rtmp://127.0.0.1:{port}/{app_name}/{stream_key}"
        command = self._proxy_command(spec, ffmpeg_path, local_url, target, sei_log_path, resolution)
        report_path = ""
        if "--output-url" in command:
            report_path = log_path + "." + secrets.token_hex(8) + ".error.json"  # unique per launch
            command = [*command, "--error-report", report_path]
        log_file = open(log_path, "w", encoding="utf-8", errors="replace")
        proxy = _Proxy(role, None, log_file, log_path, sei_log_path, report_path, port, app_name, stream_key)
        try:
            log_file.write("[proxy] command: " + " ".join(deps.mask_stream_url(_mask(part)) for part in command) + "\n")
            log_file.flush()
            flags = 0
            if os.name == "nt":
                flags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            env = os.environ.copy()
            env.pop("TTSKG_PUSH_PROXY", None)
            proxy_url = net_proxy.to_url(spec.ctx.account.get("net_proxy"))  # invalid value raises: fail closed
            if proxy_url:  # spec 005: env, not argv, because the command line is logged
                env["TTSKG_PUSH_PROXY"] = proxy_url
            key = deps.rapidapi_key()
            if key:
                env["RAPIDAPI_KEY"] = key
            proxy.process = subprocess.Popen(command, cwd=deps.runtime_base_dir(), stdin=subprocess.DEVNULL,
                                             stdout=log_file, stderr=subprocess.STDOUT, creationflags=flags, env=env)
            time.sleep(0.35)
            code = proxy.process.poll()
            if code is not None:
                tail = deps.safe_log_tail(log_path)
                raise self._failure(proxy, f"FFmpeg proxy exited early with code {code}."
                                           + (f"\n\nFFmpeg log tail:\n{tail}" if tail else ""))
            if not self._wait_for_listener(proxy):
                code = proxy.process.poll()
                tail = deps.safe_log_tail(sei_log_path)
                details = f"\n\nSEI proxy log tail:\n{tail}" if tail else ""
                if code is not None:
                    raise self._failure(proxy, f"FFmpeg proxy exited before the local listener was ready "
                                               f"with code {code}.{details}")
                raise RuntimeError(f"FFmpeg proxy did not open the local listener in time.{details}")
        except BaseException:
            self._reap([proxy])
            raise
        return proxy

    def _wait_for_listener(self, proxy):
        marker = "waiting for OBS/local RTMP connection"
        deadline = time.monotonic() + max(1, self.LISTENER_TIMEOUT_SECONDS)
        while time.monotonic() < deadline:
            if proxy.process.poll() is not None:
                return False
            if proxy.sei_log_path and os.path.exists(proxy.sei_log_path):
                try:
                    with open(proxy.sei_log_path, "r", encoding="utf-8", errors="replace") as file:
                        if marker in file.read(256 * 1024):
                            return True
                except OSError:
                    pass
            time.sleep(0.1)
        return False

    def _failure(self, proxy, message):
        cause = self.deps.read_proxy_error(proxy.report_path) if proxy.report_path else None
        return OperationError(message, cause) if cause is not None else RuntimeError(message)

    def _reap(self, proxies):
        """Stop proxies without blocking Qt; the thread is remembered so a new start can wait for it."""
        processes = [(p.process, p.log_file) for p in proxies]
        reports = [p.report_path for p in proxies if p.report_path]
        if not processes and not reports:
            return None
        thread = threading.Thread(target=reap_processes, args=(processes, reports), daemon=True, name="proxy-cleanup")
        thread.start()
        self._cleanup_threads = [t for t in self._cleanup_threads if t.is_alive()] + [thread]
        return thread

    def _check_proxy_health(self):
        if self.state not in LIVE_STATES:
            self._timers["health"].stop()
            return
        for proxy in self._proxies:
            code = proxy.process.poll() if proxy.process is not None else 0
            if code is None:
                continue
            tail = self.deps.safe_log_tail(proxy.sei_log_path)
            error = self._failure(proxy, f"The {proxy.role} FFmpeg proxy stopped with code {code}."
                                         + (f"\n\nProxy log:\n{tail}" if tail else ""))
            message = _mask(str(error))
            self._log("proxy stopped: %s", message)
            self._session["last_error"] = message
            self.server.broadcast("proxy_error", {"message": message})
            self._finish_live(f"The {proxy.role} FFmpeg proxy stopped.", remote=True, announce=False)
            return

    def current_room_id(self):
        return self._session["room_id"] or self._last_room[0]

    # -- end of a live ------------------------------------------------------
    def _finish_live(self, message, remote=False, announce=True):
        """Common tail of End, TikTok closing the room and a dead proxy: stop violation checks, exit shortly."""
        if self.state not in LIVE_STATES and self.state != "starting":
            return
        room_id = self._session["room_id"]
        self._last_room = (room_id, self._session["priority_region"])
        self._generation += 1
        self._heartbeat_in_flight = False
        self._pending = ""
        self._timers["heartbeat"].stop()
        self._timers["health"].stop()
        self._timers["safety"].stop()  # violations only matter while live: no RapidAPI calls after the end
        self._reap(self._proxies)
        self._proxies = []
        last_error = self._session["last_error"]
        self._session = {**self._blank_session(), "last_error": last_error}
        self._set_state("lingering")
        self._arm_exit(self.LINGER_EXIT_MS)
        if remote:
            if announce:
                self.server.broadcast("ended_remotely", {"message": message})
            try:
                self.on_remote_end(room_id, message)
            except Exception:
                log.exception("on_remote_end hook failed")

    # -- violation monitor --------------------------------------------------
    def _ensure_safety_monitor(self):
        if not self._timers["safety"].isActive():
            self._safety_ticks = 0
            self._timers["safety"].start()

    def _poll_safety(self):
        if self._safety_in_flight or self._ctx is None:
            return
        self._safety_in_flight = True
        include_details = self._safety_ticks % 4 == 0
        self._safety_ticks += 1
        ctx, session = self._ctx, self._session
        room_id, region = (session["room_id"], session["priority_region"]) if session["room_id"] else self._last_room
        kwargs = {"device_id": ctx.device_id, "install_id": ctx.install_id,
                  "priority_region": region, "room_id": room_id,
                  "last_time_hashtag_id": "5", "include_details": include_details}

        def worker():
            with self._new_stream() as stream:
                return stream.getViolationStatus(**kwargs)

        self._bg(worker, self._on_safety, self._on_safety_failed)

    def _on_safety_failed(self, error):
        self._safety_in_flight = False
        self._log("violation check failed: %s", error)

    def _on_safety(self, result):
        self._safety_in_flight = False
        result = result if isinstance(result, dict) else {}
        ids = set(result.get("active_violation_ids") or [])
        safety = {"status": str(result.get("status") or "OK"),
                  "active_violation_count": int(result.get("active_violation_count") or 0),
                  "history_violation_count": result.get("history_violation_count")}
        new_ids, self._violation_ids = ids - self._violation_ids, ids
        if new_ids:
            summaries = [str(item) for item in (result.get("active_violation_summaries") or [])]
            self.server.broadcast("violation", {"items": summaries or ["A new LIVE violation was detected."]})
        if safety != self._safety:
            self._safety = safety
            self.server.broadcast("safety", {"status": safety["status"],
                                             "active_violation_count": safety["active_violation_count"]})
        try:
            self.on_safety_result(result)
        except Exception:
            log.exception("on_safety_result hook failed")

    # -- exit ---------------------------------------------------------------
    def exit_agent(self, reason):
        if self._exiting:
            return
        if self.state in LIVE_STATES or self.state == "starting":
            self._log("exit ignored (%s): a live is running", reason)
            return
        self._exiting = True
        self._log("exiting: %s", reason)
        for timer in self._timers.values():
            timer.stop()
        self._reap(self._proxies)
        self._proxies = []
        for thread in self._cleanup_threads:
            thread.join(timeout=8)
        self.server.close()
        self._on_exit()


class TelegramAlerts:
    """Telegram alerts of one agent (D4/D15): new violation, account restricted, live ended by TikTok.

    The sent-state lives in ``agent_state.json`` (D19) and is saved BEFORE sending, even while alerts are off,
    so turning alerts on later never replays old violations and a crash never sends one twice.
    """
    KEEP_IDS = 200

    def __init__(self, store, account_id, config_path, room_id=lambda: "", notify=None):
        from Libs import telegram_notify
        self.store, self.account_id, self.config_path = store, account_id, config_path
        self.room_id, self.notify = room_id, notify or telegram_notify

    def _chat_id(self):
        """The configured chat id, or '' while alerts are off or the build has no bot token."""
        config = {}
        try:
            with open(self.config_path, encoding="utf-8") as file:
                config = json.load(file)
        except (OSError, ValueError):
            pass
        config = config if isinstance(config, dict) else {}
        chat_id = str(config.get("telegram_chat_id") or "").strip()
        return chat_id if config.get("telegram_enabled") is True and self.notify.is_configured() else ""

    def _label(self):
        try:
            account = self.store.get(self.account_id) or {}
        except Exception:  # registry locked or unreadable: the alert still goes out under the account id
            account = {}
        return str(account.get("label") or self.account_id)

    def _load_state(self):
        """``agent_state.json`` as a dict; ``None`` when it cannot be read right now (skip this poll, never reset it)."""
        try:
            with open(self.store.agent_state_path(self.account_id), encoding="utf-8") as file:
                state = json.load(file)
        except FileNotFoundError:
            return {}
        except OSError:
            return None
        except ValueError:
            return {}
        return state if isinstance(state, dict) else {}

    def _send(self, text):
        chat_id = self._chat_id()
        if chat_id:
            self.notify.send_async(chat_id, text)

    def on_safety_result(self, result):
        state = self._load_state()
        if state is None:
            return
        notified = [str(item) for item in state.get("telegram_notified_violation_ids") or []]
        new = self.notify.select_new_violations(result.get("active_violation_records"),
                                                result.get("active_violation_summaries"), notified)
        messages, changed = [], False
        if new:
            state["telegram_notified_violation_ids"] = (notified + [item[0] for item in new])[-self.KEEP_IDS:]
            changed = True
            messages.append(self.notify.format_violation_message(
                self._label(), self.notify.hostname(), [item[1] for item in new], self.room_id()))
        details = self.notify.restricted_details(result)  # None: this poll did not carry create_info
        if details is not None:
            restricted, lines = details
            if restricted != bool(state.get("telegram_last_restricted")):
                state["telegram_last_restricted"] = restricted
                changed = True
                if restricted:
                    messages.append(self.notify.format_restricted_message(self._label(), self.notify.hostname(), lines))
        if changed:
            self.store.save_agent_state(self.account_id, state)
        for text in messages:
            self._send(text)

    def on_remote_end(self, room_id, message):
        self._send(self.notify.format_remote_end_message(self._label(), self.notify.hostname(), room_id, message))


def _redirect_output(path):
    stream = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stderr = stream
    logging.basicConfig(stream=stream, level=logging.INFO, force=True,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("urllib3").setLevel(logging.ERROR)  # its warnings can quote request URLs (Telegram bot token)


def run_agent(account_id, deps):
    """Entry point of ``--agent --account <id>``. Exit codes: 2 unknown account, 3 already running, 4 no data dir."""
    if not data_dir_available()[0]:
        return EXIT_NO_DATA_DIR
    _redirect_output(os.path.join(deps.runtime_logs_dir(), f"agent_{account_id}.log"))
    lock = AccountLock(default_lock_dir(), account_id)
    for _ in range(3):  # the panel's "Running?" probe holds the lock for a moment
        if lock.acquire():
            break
        time.sleep(0.2)
    else:
        log.info("another agent already holds the lock for %s", account_id)
        return EXIT_LOCKED
    code = EXIT_OK
    try:
        store = AccountStore(user_data_dir())
        account = store.get(account_id)
        if account is None:
            log.info("unknown account %s", account_id)
            return EXIT_NO_ACCOUNT
        try:
            net_proxy.set_active(account.get("net_proxy", ""))  # spec 005: every TikTok call of this agent
        except ValueError:
            log.info("invalid proxy for %s", account_id)  # sessions will refuse to start: never go direct
        hold_running_mutex()
        app = QCoreApplication.instance() or QCoreApplication(sys.argv)
        holder = {}
        server = JsonLineServer(agent_server_name(account_id), lambda cmd, args, reply: holder["agent"].handle(cmd, args, reply))
        agent = StreamAgent(account_id, store, deps, server, on_exit=app.quit)
        alerts = TelegramAlerts(store, account_id, config_path(), room_id=agent.current_room_id)
        agent.on_safety_result, agent.on_remote_end = alerts.on_safety_result, alerts.on_remote_end
        holder["agent"] = agent
        if not server.start():
            log.info("cannot open the agent pipe")
            return EXIT_LOCKED
        agent.begin()
        code = app.exec()
        server.close()
        return code
    except Exception:
        log.exception("agent crashed")
        return 1
    finally:
        lock.release()
