"""Spec 005 T2: every TikTok HTTP session goes through the account proxy and fails closed."""
import json
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

from Libs import device_gen, domain_routing, mobile_device_gen, net_proxy
from Libs.accounts import AccountStore

SECRET = "s3cretPW"


class FakeProxy:
    """Records the first request head of each connection and answers it with ``status``."""

    def __init__(self, status=503):
        self.status = status
        self.heads = []
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.port = self.server.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                self.heads.append(data.decode("latin-1"))
                conn.sendall(f"HTTP/1.1 {self.status} Nope\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())

    @property
    def text(self):
        return f"127.0.0.1:{self.port}:user:{SECRET}"

    def close(self):
        self.server.close()


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.proxy = FakeProxy()
        self.addCleanup(self.proxy.close)
        self.addCleanup(net_proxy.set_active, "")

    def assert_tunnelled_and_failed(self, session):
        with self.assertRaises(Exception) as caught:
            session.get("https://example.invalid/", timeout=10)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertTrue(self.proxy.heads, "request did not reach the proxy")
        head = self.proxy.heads[-1]
        self.assertTrue(head.startswith("CONNECT example.invalid:443"), head.splitlines()[0])
        self.assertIn("proxy-authorization: basic", head.lower())

    def test_every_session_factory_uses_the_process_proxy(self):
        import TiktokStreamKeyGenerator as app
        net_proxy.set_active(self.proxy.text)
        for factory in (app._new_http_session, device_gen._new_http_session,
                        domain_routing._new_http_session, mobile_device_gen._new_http_session):
            with self.subTest(factory=factory.__module__):
                with factory() as session:
                    self.assert_tunnelled_and_failed(session)

    def test_http_get_uses_the_process_proxy(self):
        import TiktokStreamKeyGenerator as app
        net_proxy.set_active(self.proxy.text)
        with self.assertRaises(Exception) as caught:
            app._http_get("https://example.invalid/", timeout=10)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertTrue(self.proxy.heads[-1].startswith("CONNECT example.invalid:443"))


class StreamProxyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = AccountStore(tmp.name)
        cookies = os.path.join(tmp.name, "src.json")
        with open(cookies, "w", encoding="utf-8") as file:
            json.dump([{"name": "sessionid", "value": "abc"}], file)
        self.a = self.store.create(cookies_source=cookies)
        self.b = self.store.create(cookies_source=cookies)
        self.c = self.store.create(cookies_source=cookies)
        self.store.update(self.a["id"], net_proxy="10.0.0.1:3101:ua:pa")
        self.store.update(self.b["id"], net_proxy="10.0.0.2:3102:ub:pb")
        self.addCleanup(net_proxy.set_active, "")

    def make_stream(self, account):
        import TiktokStreamKeyGenerator as app
        seen = {}

        def headers(session):
            seen["proxies"] = dict(session.proxies)  # proxy must already be set when headers may hit the network
            return {}
        with mock.patch.object(app, "CONFIG_PATH", os.path.join(self.store.root, "config.json")), \
                mock.patch.object(app, "build_common_headers", headers):
            stream = app.Stream(cookies_path=self.store.cookies_path(account), device_type="pc", device_profile={})
        stream.s.close()
        return stream, seen

    def test_stream_uses_the_cookie_owner_proxy_not_the_process_default(self):
        net_proxy.set_active("10.0.0.2:3102:ub:pb")  # panel already switched to account B
        stream, seen = self.make_stream(self.a)
        self.assertEqual(stream.proxy_url, "http://ua:pa@10.0.0.1:3101")
        self.assertEqual(seen["proxies"]["https"], "http://ua:pa@10.0.0.1:3101")

    def test_stream_of_account_without_proxy_goes_direct_even_with_a_default(self):
        net_proxy.set_active("10.0.0.2:3102:ub:pb")
        stream, seen = self.make_stream(self.c)
        self.assertEqual(stream.proxy_url, "")
        self.assertFalse(seen["proxies"])

    def test_stream_with_a_broken_proxy_fails_closed(self):  # D4: never go direct
        self.store.update(self.a["id"], net_proxy="bad host:1:ua:secretpw")
        with self.assertRaises(ValueError) as raised:
            self.make_stream(self.a)
        self.assertNotIn("secretpw", str(raised.exception))
        with self.assertRaises(ValueError):  # broken process default stays active; cookie owner unknown
            net_proxy.set_active("bad host:1:ub:secretpw")
        with self.assertRaises(ValueError):
            import TiktokStreamKeyGenerator as app
            with mock.patch.object(app, "CONFIG_PATH", os.path.join(self.store.root, "config.json")), \
                    mock.patch.object(app, "build_common_headers") as headers:
                app.Stream(cookies_path=os.path.join(self.store.root, "stranger.json"), device_type="pc",
                           device_profile={})
        headers.assert_not_called()


if __name__ == "__main__":
    unittest.main()
