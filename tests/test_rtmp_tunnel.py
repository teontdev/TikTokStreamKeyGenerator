"""Spec 005 T4: RTMP tunnel through an HTTP CONNECT proxy (offline)."""
import base64
import io
import os
import shutil
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

from Libs import rtmp_tunnel
from Libs import ffmpeg_sei_proxy
from Libs.ffmpeg_sei_proxy import ffmpeg_push_cmd

SECRET = "s3cretPW"
ROOT = Path(__file__).resolve().parents[1]


class FakeProxy:
    """Accepts CONNECT; replies `status`; on 200 relays to the requested target."""

    def __init__(self, status=200, target=None):
        self.status, self.target = status, target
        self.requests = []
        self.conns = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def url(self, userinfo=f"us%40er:{SECRET}"):
        return f"http://{userinfo}@127.0.0.1:{self.port}"

    def _accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.conns.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = conn.recv(1024)
            if not chunk:
                return
            buf += chunk
        self.requests.append(buf.decode())
        conn.sendall(f"HTTP/1.1 {self.status} X\r\n\r\n".encode())
        if self.status != 200:
            conn.close()
            return
        up = socket.create_connection(self.target)
        self.conns.append(up)
        threading.Thread(target=rtmp_tunnel._pump, args=(up, conn), daemon=True).start()
        rtmp_tunnel._pump(conn, up)

    def close(self):
        self.sock.close()
        for conn in self.conns:
            try:
                conn.close()
            except OSError:
                pass


class PushTargetTests(unittest.TestCase):
    def test_two_segments(self):
        self.assertEqual(rtmp_tunnel.push_target("rtmp://h.example/game/key"),
                         ("/game/key", "rtmp://h.example:1935/game", "h.example", 1935, False))

    def test_three_segments_with_port_and_query(self):
        self.assertEqual(rtmp_tunnel.push_target("rtmp://h.example:1936/a/b/key?x=1&y=2"),
                         ("/a/b/key?x=1&y=2", "rtmp://h.example:1936/a/b", "h.example", 1936, False))

    def test_rtmps_default_port(self):
        self.assertEqual(rtmp_tunnel.push_target("rtmps://h.example/game/key?s=z"),
                         ("/game/key?s=z", "rtmps://h.example:443/game", "h.example", 443, True))
        self.assertEqual(rtmp_tunnel.push_target("rtmps://h.example:444/a/b/c")[1:],
                         ("rtmps://h.example:444/a/b", "h.example", 444, True))

    def test_userinfo_dropped_from_tcurl(self):
        self.assertEqual(rtmp_tunnel.push_target("rtmp://u:p@h.example/game/key")[1],
                         "rtmp://h.example:1935/game")


class OpenUpstreamTests(unittest.TestCase):
    def test_407_raises_without_secret(self):
        proxy = FakeProxy(407)
        self.addCleanup(proxy.close)
        with self.assertRaises(OSError) as ctx:
            rtmp_tunnel.open_upstream(proxy.url(), "t.example", 1935, False)
        self.assertIn("407", str(ctx.exception))
        self.assertNotIn(SECRET, str(ctx.exception))

    def test_200_sends_connect_and_basic_auth(self):
        echo = socket.socket()
        echo.bind(("127.0.0.1", 0))
        echo.listen(1)
        self.addCleanup(echo.close)
        proxy = FakeProxy(200, echo.getsockname())
        self.addCleanup(proxy.close)
        rtmp_tunnel.open_upstream(proxy.url(), "t.example", 1935, False).close()
        request = proxy.requests[0]
        self.assertTrue(request.startswith("CONNECT t.example:1935 HTTP/1.1\r\nHost: t.example:1935\r\n"))
        token = base64.b64encode(f"us@er:{SECRET}".encode()).decode()
        self.assertIn(f"Proxy-Authorization: Basic {token}\r\n", request)


class TunnelTests(unittest.TestCase):
    def test_pumps_both_ways(self):
        echo = socket.socket()
        echo.bind(("127.0.0.1", 0))
        echo.listen(1)
        self.addCleanup(echo.close)

        def serve():
            conn, _ = echo.accept()
            with conn:
                try:
                    while True:
                        data = conn.recv(4096)
                        if not data:
                            return
                        conn.sendall(data)
                except OSError:
                    return
        threading.Thread(target=serve, daemon=True).start()
        proxy = FakeProxy(200, echo.getsockname())
        self.addCleanup(proxy.close)
        tunnel = rtmp_tunnel.Tunnel(proxy.url(), "rtmp://t.example/game/key?a=b", io.StringIO())
        self.addCleanup(tunnel.close)
        self.assertTrue(tunnel.local_url.startswith("rtmp://127.0.0.1:"))
        self.assertTrue(tunnel.local_url.endswith("/game/key?a=b"))
        self.assertEqual(tunnel.tcurl, "rtmp://t.example:1935/game")
        port = int(tunnel.local_url.split(":")[2].split("/")[0])
        client = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(client.close)
        client.sendall(b"hello")
        self.assertEqual(client.recv(16), b"hello")

    def test_accepts_exactly_one_client(self):
        echo = socket.socket()
        echo.bind(("127.0.0.1", 0))
        echo.listen(1)
        self.addCleanup(echo.close)

        def serve():
            conn, _ = echo.accept()
            with conn:
                conn.sendall(b"x")
                time.sleep(0.5)
        threading.Thread(target=serve, daemon=True).start()
        proxy = FakeProxy(200, echo.getsockname())
        self.addCleanup(proxy.close)
        tunnel = rtmp_tunnel.Tunnel(proxy.url(), "rtmp://t.example/game/key", io.StringIO())
        self.addCleanup(tunnel.close)
        port = int(tunnel.local_url.split(":")[2].split("/")[0])
        first = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(first.close)
        self.assertEqual(first.recv(1), b"x")  # upstream is up, so the listener is already closed
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
        self.assertEqual(len(proxy.requests), 1)

    def test_upstream_failure_closes_client_and_logs_no_secret(self):
        proxy = FakeProxy(407)
        self.addCleanup(proxy.close)
        log = io.StringIO()
        tunnel = rtmp_tunnel.Tunnel(proxy.url(), "rtmp://t.example/game/key", log)
        self.addCleanup(tunnel.close)
        port = int(tunnel.local_url.split(":")[2].split("/")[0])
        client = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(client.close)
        self.assertEqual(client.recv(16), b"")
        time.sleep(0.2)
        self.assertIn("[tunnel] upstream failed: OSError", log.getvalue())
        self.assertNotIn(SECRET, log.getvalue())
        self.assertNotIn("127.0.0.1:%d" % proxy.port, log.getvalue())


class PushCmdTests(unittest.TestCase):
    def test_tcurl_inserted_before_url(self):
        cmd = ffmpeg_push_cmd("ff", "rtmp://x/a/b", "rtmp://t/a")
        self.assertEqual(cmd[-3:], ["-rtmp_tcurl", "rtmp://t/a", "rtmp://x/a/b"])

    def test_without_tcurl_unchanged(self):
        cmd = ffmpeg_push_cmd("ff", "rtmp://x/a/b")
        self.assertEqual(cmd[-3:], ["-f", "flv", "rtmp://x/a/b"])
        self.assertNotIn("-rtmp_tcurl", cmd)


def _find_ffmpeg():
    for candidate in (ROOT / "build" / "TiktokStreamKeyGenerator.dist" / "bin" / "ffmpeg.exe",
                      ROOT / "bin" / "ffmpeg.exe"):
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ffmpeg")


FFMPEG = _find_ffmpeg()


class RtmpRecorder:
    """Minimal RTMP server: plain handshake, then records the bytes after C2 (the `connect` command)."""

    def __init__(self, seconds=1.5):
        self.seconds = seconds
        self.connections = 0
        self.recorded = b""
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.done = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.connections += 1
            if self.connections == 1:
                threading.Thread(target=self._serve, args=(conn,), daemon=True).start()
            else:
                conn.close()

    @staticmethod
    def _read_exact(conn, count):
        buf = b""
        while len(buf) < count:
            chunk = conn.recv(count - len(buf))
            if not chunk:
                raise OSError("eof")
            buf += chunk
        return buf

    def _serve(self, conn):
        try:
            conn.settimeout(10)
            c01 = self._read_exact(conn, 1537)
            conn.sendall(b"\x03" + bytes(1536) + c01[1:])
            self._read_exact(conn, 1536)
            conn.settimeout(0.2)
            deadline = time.time() + self.seconds
            while time.time() < deadline:
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                self.recorded += chunk
        except OSError:
            pass
        finally:
            conn.close()
            self.done.set()

    def close(self):
        self.sock.close()


def _amf_string(data, key):
    """Value of the AMF0 object property `key` (string-typed) in the de-chunked connect payload."""
    marker = struct.pack(">H", len(key)) + key.encode() + b"\x02"
    pos = data.find(marker)
    if pos < 0:
        return None
    pos += len(marker)
    (length,) = struct.unpack(">H", data[pos:pos + 2])
    return data[pos + 2:pos + 2 + length].decode()


@unittest.skipUnless(FFMPEG, "ffmpeg not found")
class FfmpegIntegrationTests(unittest.TestCase):
    """Proves the app/tcUrl sent through the tunnel equals what ffmpeg sends when pushing directly."""

    @classmethod
    def setUpClass(cls):
        cls.flv = subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=5",
             "-t", "1", "-c:v", "flv1", "-f", "flv", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, check=True).stdout

    def _push(self, cmd, recorder):
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            _, err = proc.communicate(self.flv, timeout=60)
        finally:
            proc.kill()
        self.assertTrue(recorder.done.wait(10))
        data = recorder.recorded.replace(b"\xc3", b"")  # chunk continuation markers
        return _amf_string(data, "app"), _amf_string(data, "tcUrl"), err

    def _compare(self, path):
        direct = RtmpRecorder()
        self.addCleanup(direct.close)
        app, tcurl, err = self._push(
            ffmpeg_push_cmd(FFMPEG, f"rtmp://127.0.0.1:{direct.port}{path}"), direct)
        self.assertTrue(app and tcurl, f"direct push recorded no connect command: {err.decode()}")

        target = RtmpRecorder()
        self.addCleanup(target.close)
        proxy = FakeProxy(200, ("127.0.0.1", target.port))
        self.addCleanup(proxy.close)
        tunnel = rtmp_tunnel.Tunnel(proxy.url(), f"rtmp://127.0.0.1:{target.port}{path}", io.StringIO())
        self.addCleanup(tunnel.close)
        t_app, t_tcurl, err = self._push(ffmpeg_push_cmd(FFMPEG, tunnel.local_url, tunnel.tcurl), target)
        self.assertTrue(t_app and t_tcurl, f"tunnel push recorded no connect command: {err.decode()}")
        # tcUrl embeds the port, which differs per server; compare with it normalised.
        self.assertEqual(t_app, app)
        self.assertEqual(t_tcurl.replace(f":{target.port}", ":P"), tcurl.replace(f":{direct.port}", ":P"))
        self.assertEqual(len(proxy.requests), 1)
        self.assertEqual(target.connections, 1, "ffmpeg must use a single TCP connection")

    def test_two_segment_path(self):
        self._compare("/game/key")

    def test_two_segment_path_with_query(self):
        self._compare("/game/key?sign=abc&t=1")

    def test_three_segment_path(self):
        self._compare("/a/b/key")


class RelayWiringTests(unittest.TestCase):
    def _args(self, **extra):
        return Namespace(input_flv="pipe", output_url="rtmp://t.example/game/key?s=1", ffmpeg="ff",
                         dump_output_flv="", fps=60, push_proxy=f"http://u:{SECRET}@127.0.0.1:9", **extra)

    def test_relay_pushes_through_tunnel_and_closes_it(self):
        popen_calls, log = [], io.StringIO()

        def fake_inject(src, output_factory, signer, fps, log):
            output_factory()

        def fake_popen(cmd, **kwargs):
            popen_calls.append((cmd, kwargs))
            return mock.Mock(poll=lambda: 0, wait=lambda: 0, stdin=io.BytesIO())

        with mock.patch.object(ffmpeg_sei_proxy.subprocess, "Popen", fake_popen), \
                mock.patch.object(ffmpeg_sei_proxy, "inject_stream", fake_inject), \
                mock.patch.object(ffmpeg_sei_proxy, "pump_stderr", lambda *a: None):
            self.assertEqual(ffmpeg_sei_proxy._relay_once(self._args(), mock.Mock(), log), 0)
        cmd, kwargs = popen_calls[0]
        self.assertTrue(cmd[-1].startswith("rtmp://127.0.0.1:"))
        self.assertTrue(cmd[-1].endswith("/game/key?s=1"))
        self.assertEqual(cmd[cmd.index("-rtmp_tcurl") + 1], "rtmp://t.example:1935/game")
        self.assertNotIn("env", kwargs)  # children inherit os.environ, which main() has already scrubbed
        self.assertNotIn(SECRET, log.getvalue())
        self.assertIn("[tunnel] push via proxy 127.0.0.1:9", log.getvalue())
        port = int(cmd[-1].split(":")[2].split("/")[0])
        with self.assertRaises(OSError):  # tunnel listener closed by _relay_once's finally
            socket.create_connection(("127.0.0.1", port), timeout=2).close()

    def test_without_proxy_pushes_directly(self):
        popen_calls = []

        def fake_popen(cmd, **kwargs):
            popen_calls.append(cmd)
            return mock.Mock(poll=lambda: 0, wait=lambda: 0, stdin=io.BytesIO())

        args = self._args()
        args.push_proxy = ""
        with mock.patch.object(ffmpeg_sei_proxy.subprocess, "Popen", fake_popen), \
                mock.patch.object(ffmpeg_sei_proxy, "inject_stream", lambda s, f, *a: f()), \
                mock.patch.object(ffmpeg_sei_proxy, "pump_stderr", lambda *a: None):
            ffmpeg_sei_proxy._relay_once(args, mock.Mock(), io.StringIO())
        self.assertEqual(popen_calls[0][-1], "rtmp://t.example/game/key?s=1")
        self.assertNotIn("-rtmp_tcurl", popen_calls[0])

    def test_main_removes_proxy_from_environment(self):
        seen = {}
        argv = ["x", "--ffmpeg", "ff", "--input-flv", "pipe", "--output-url", "rtmp://t.example/a/k"]
        with mock.patch.dict(os.environ, {"TTSKG_PUSH_PROXY": "http://u:pw@127.0.0.1:9"}), \
                mock.patch.object(sys, "argv", argv), \
                mock.patch.object(ffmpeg_sei_proxy, "_run_proxy", lambda args: seen.update(args=args) or 0):
            ffmpeg_sei_proxy.main()
            self.assertNotIn("TTSKG_PUSH_PROXY", os.environ)
        self.assertEqual(seen["args"].push_proxy, "http://u:pw@127.0.0.1:9")


if __name__ == "__main__":
    unittest.main()
