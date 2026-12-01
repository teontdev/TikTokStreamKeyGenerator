import unittest
from types import SimpleNamespace

from Libs import net_proxy


class ParseTests(unittest.TestCase):
    def test_valid_forms(self):
        self.assertEqual(net_proxy.parse(" 1.2.3.4:8080 "), "1.2.3.4:8080")
        self.assertEqual(net_proxy.parse("nas.local:3101:u:p"), "nas.local:3101:u:p")
        self.assertEqual(net_proxy.parse("1.2.3.4:1:user:pa:ss"), "1.2.3.4:1:user:pa:ss")
        self.assertEqual(net_proxy.parse(""), "")
        self.assertEqual(net_proxy.parse(None), "")

    def test_invalid_forms_never_echo_the_secret(self):
        for text in ("1.2.3.4", "1.2.3.4:80:onlyuser", "1.2.3.4:0:u:secretpw", "1.2.3.4:70000:u:secretpw",
                     "a@b:80:u:secretpw", "a b:80", "a/b:80", ":80:u:secretpw", "1.2.3.4:x:u:secretpw",
                     "1.2.3.4:80::secretpw", "1.2.3.4:８０:u:secretpw", "ho#st:80:u:secretpw",
                     "ho?st:80:u:secretpw", "[1.2.3.4]:80:u:secretpw", "ho\st:80:u:secretpw",
                     "ho%st:80:u:secretpw", "ho／st:80:u:secretpw", "host:80:u:secretpw", 8080,
                     ".:1:u:secretpw", "..:1:u:secretpw", "a..:1:u:secretpw", "a..b:1:u:secretpw",
                     "192.168.1.10..:1:u:secretpw", ".a:1:u:secretpw"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    net_proxy.parse(text)
                self.assertNotIn("secretpw", str(caught.exception))

    def test_to_url_quotes_credentials_and_mask_hides_them(self):
        self.assertEqual(net_proxy.to_url("1.2.3.4:8080"), "http://1.2.3.4:8080")
        self.assertEqual(net_proxy.to_url("1.2.3.4:8080:u@x:p:w/"), "http://u%40x:p%3Aw%2F@1.2.3.4:8080")
        self.assertEqual(net_proxy.to_url(""), "")
        self.assertEqual(net_proxy.mask("1.2.3.4:8080:u:secretpw"), "1.2.3.4:8080")
        self.assertEqual(net_proxy.mask(""), "")
        self.assertEqual(net_proxy.mask("garbage:u:secretpw"), "invalid proxy")


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(net_proxy.set_active, "")

    def session(self):
        return SimpleNamespace(proxies={}, trust_env=True)

    def test_none_uses_process_default(self):
        net_proxy.set_active("1.2.3.4:8080:u:p")
        session = net_proxy.apply(self.session())
        self.assertEqual(session.proxies["https"], "http://u:p@1.2.3.4:8080")
        self.assertEqual(session.proxies["all"], "http://u:p@1.2.3.4:8080")
        self.assertFalse(session.trust_env)

    def test_empty_text_means_direct_even_with_a_default(self):
        net_proxy.set_active("1.2.3.4:8080")
        session = self.session()
        session.proxies = {"https": "http://stale"}
        net_proxy.apply(session, "")
        self.assertEqual(session.proxies, {})

    def test_no_default_and_none_leaves_session_alone(self):
        session = net_proxy.apply(self.session())
        self.assertEqual(session.proxies, {})
        self.assertTrue(session.trust_env)

    def test_explicit_text_overrides_default(self):
        net_proxy.set_active("1.2.3.4:8080")
        session = net_proxy.apply(self.session(), "5.6.7.8:9000")
        self.assertEqual(session.proxies["https"], "http://5.6.7.8:9000")

    def test_set_active_rejects_bad_value(self):
        for bad in ("garbage", 8080):
            net_proxy.set_active("1.2.3.4:8080")
            with self.assertRaises(ValueError):
                net_proxy.set_active(bad)
            with self.assertRaises(ValueError):
                net_proxy.apply(self.session())
        net_proxy.set_active("1.2.3.4:8080")
        with self.assertRaises(ValueError):
            net_proxy.set_active("garbage")
        with self.assertRaises(ValueError):  # fail closed: never fall back to the previous account's proxy
            net_proxy.apply(self.session())


if __name__ == "__main__":
    unittest.main()
