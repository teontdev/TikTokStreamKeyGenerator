import json
import os
import tempfile
import unittest
from unittest import mock

from Libs import accounts
from Libs.accounts import AccountLock, AccountStore, AccountStoreError

COOKIES = [{"name": "sessionid", "value": "abc"}]


class AccountsTestBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.store = AccountStore(self.root)

    def write(self, name, data):
        path = os.path.join(self.root, name)
        with open(path, "w", encoding="utf-8") as file:
            json.dump(data, file)
        return path


class AccountStoreTests(AccountsTestBase):
    def test_create_copies_cookies_with_relative_path(self):
        source = self.write("src.json", COOKIES)
        account = self.store.create(cookies_source=source)
        self.assertEqual(account["cookies_path"], f"accounts/{account['id']}/cookies.json")
        self.assertEqual(account["label"], "Account 1")
        copied = self.store.cookies_path(account)
        self.assertTrue(os.path.isfile(copied))
        self.assertEqual(self.store.load()[0]["id"], account["id"])

    def test_net_proxy_for_cookies_finds_the_cookie_owner(self):
        source = self.write("src.json", COOKIES)
        with_proxy = self.store.create(cookies_source=source)
        without = self.store.create(cookies_source=source)
        self.store.update(with_proxy["id"], net_proxy="1.2.3.4:8080:u:p")
        path = self.store.cookies_path(with_proxy)
        self.assertEqual(self.store.net_proxy_for_cookies(path), "1.2.3.4:8080:u:p")
        self.assertEqual(self.store.net_proxy_for_cookies(path.upper() if os.name == "nt" else path),
                         "1.2.3.4:8080:u:p")
        self.assertEqual(self.store.net_proxy_for_cookies(self.store.cookies_path(without)), "")
        self.assertIsNone(self.store.net_proxy_for_cookies(os.path.join(self.root, "other.json")))
        self.assertIsNone(self.store.net_proxy_for_cookies(""))
        self.store.update(with_proxy["id"], net_proxy=None)  # hand-edited null = no proxy, not "unknown owner"
        self.assertEqual(self.store.net_proxy_for_cookies(path), "")

    def test_shared_cookies_with_different_proxies_fail_closed(self):
        source = self.write("src.json", COOKIES)
        a, b = self.store.create(cookies_source=source), self.store.create(cookies_source=source)
        shared = self.store.cookies_path(a)
        self.store.update(b["id"], cookies_path=shared)
        self.assertEqual(self.store.net_proxy_for_cookies(shared), "")
        self.store.update(b["id"], net_proxy="1.2.3.4:8080:u:secretpw")
        with self.assertRaises(AccountStoreError) as raised:
            self.store.net_proxy_for_cookies(shared)
        self.assertNotIn("secretpw", str(raised.exception))

    def test_create_rejects_invalid_cookies_without_leaving_account(self):
        bad = self.write("bad.json", {"nope": 1})
        with self.assertRaises(RuntimeError):
            self.store.create(cookies_source=bad)
        self.assertEqual(self.store.load(), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, "accounts")))

    def test_proxy_ports_and_gap_reuse(self):
        a, b, c = (self.store.create() for _ in range(3))
        self.assertEqual([a["proxy_port"], b["proxy_port"], c["proxy_port"]], [19350, 19352, 19354])
        self.store.remove(b["id"])
        self.assertEqual(self.store.create()["proxy_port"], 19352)

    def test_corrupt_registry_raises_and_is_not_overwritten(self):
        path = os.path.join(self.root, "accounts.json")
        with open(path, "w", encoding="utf-8") as file:
            file.write("{broken")
        with self.assertRaises(AccountStoreError):
            self.store.create()
        with open(path, encoding="utf-8") as file:
            self.assertEqual(file.read(), "{broken")

    def test_remove_moves_directory_to_removed(self):
        account = self.store.create(cookies_source=self.write("src.json", COOKIES))
        self.store.remove(account["id"])
        self.assertEqual(self.store.load(), [])
        removed = os.listdir(os.path.join(self.root, "accounts", "_removed"))
        self.assertEqual(len(removed), 1)
        self.assertTrue(removed[0].startswith(account["id"] + "-"))
        self.assertFalse(os.path.exists(self.store.account_dir(account["id"])))

    def test_update_unknown_account_raises(self):
        with self.assertRaises(AccountStoreError):
            self.store.update("missing", label="x")

    def test_update_profile_keeps_existing_keys(self):
        account = self.store.create()
        self.store.update_profile(account["id"], title="a", device_type="pc")
        self.store.update_profile(account["id"], title="b")
        self.assertEqual(self.store.load_profile(account["id"]), {"title": "b", "device_type": "pc"})

    def test_missing_or_corrupt_profile_and_state_are_empty(self):
        account = self.store.create()
        self.assertEqual(self.store.load_profile(account["id"]), {})
        with open(self.store.profile_path(account["id"]), "w", encoding="utf-8") as file:
            file.write("oops")
        self.assertEqual(self.store.load_profile(account["id"]), {})
        self.assertEqual(self.store.load_agent_state(account["id"]), {})

    def test_agent_state_round_trip(self):
        account = self.store.create()
        state = {"telegram_notified_violation_ids": ["1"], "telegram_last_restricted": True}
        self.store.save_agent_state(account["id"], state)
        self.assertEqual(self.store.load_agent_state(account["id"]), state)

    def test_relative_cookies_path_inside_and_outside_root(self):
        inside = os.path.join(self.root, "accounts", "x", "cookies.json")
        self.assertEqual(self.store.relative_cookies_path(inside), "accounts/x/cookies.json")
        with tempfile.TemporaryDirectory() as other:
            outside = os.path.join(other, "c.json")
            self.assertEqual(self.store.relative_cookies_path(outside), os.path.abspath(outside))
            self.assertEqual(self.store.cookies_path({"id": "x", "cookies_path": outside}), os.path.normpath(outside))


class MigrationTests(AccountsTestBase):
    def test_migrates_legacy_config_without_touching_it(self):
        legacy = {
            "cookies_path": os.path.join(self.root, "cookies_old.json"),
            "device_id": "111", "install_id": "222", "title": "My live",
            "allow_gifts": False, "rapidapi_key": "secret", "custom_future_option": 1,
        }
        config = self.write("config.json", legacy)
        with open(config, "rb") as file:
            before = file.read()
        default_cookies = os.path.join(self.root, "cookies.json")

        accounts_list = self.store.ensure_migrated(config, default_cookies)

        self.assertEqual(len(accounts_list), 1)
        account = accounts_list[0]
        self.assertEqual(account["label"], "Account 1")
        self.assertEqual(account["cookies_path"], "cookies_old.json")
        self.assertFalse(os.path.exists(os.path.join(self.store.account_dir(account["id"]), "cookies.json")))
        profile = self.store.load_profile(account["id"])
        self.assertEqual(profile["title"], "My live")
        self.assertIs(profile["allow_gifts"], False)
        self.assertEqual(profile["devices"], {"pc": {"device_id": "111", "install_id": "222"}})
        self.assertNotIn("rapidapi_key", profile)
        self.assertNotIn("custom_future_option", profile)
        with open(config, "rb") as file:
            self.assertEqual(file.read(), before)
        self.assertEqual(self.store.ensure_migrated(config, default_cookies), accounts_list)

    def test_failed_migration_is_retried_on_next_start(self):
        config = self.write("config.json", {"title": "t", "device_id": "1"})
        with mock.patch.object(AccountStore, "_save", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                self.store.ensure_migrated(config, "x")
        self.assertFalse(os.path.exists(self.store.registry_path))
        account = self.store.ensure_migrated(config, "x")[0]
        self.assertEqual(self.store.load_profile(account["id"])["title"], "t")

    def test_migrate_without_config_uses_default_cookies_or_empty_account(self):
        result = self.store.ensure_migrated(os.path.join(self.root, "config.json"), "x")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["cookies_path"], f"accounts/{result[0]['id']}/cookies.json")
        self.assertEqual(self.store.load_profile(result[0]["id"]), {})

    def test_migrate_config_without_cookies_path_uses_default_cookies(self):
        config = self.write("config.json", {"title": "t"})
        default_cookies = os.path.join(self.root, "cookies.json")
        account = self.store.ensure_migrated(config, default_cookies)[0]
        self.assertEqual(account["cookies_path"], "cookies.json")


class LockTests(unittest.TestCase):
    def test_second_lock_with_same_name_fails_until_released(self):
        with tempfile.TemporaryDirectory() as lock_dir:
            first, second = AccountLock(lock_dir, "a1"), AccountLock(lock_dir, "a1")
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            self.assertTrue(AccountLock.is_locked_elsewhere(lock_dir, "a1"))
            first.release()
            self.assertFalse(AccountLock.is_locked_elsewhere(lock_dir, "a1"))
            self.assertTrue(second.acquire())
            second.release()

    def test_default_lock_dir_follows_app_home(self):
        with mock.patch.object(accounts.app_paths, "app_home_dir", return_value=os.path.join("x", "home")):
            self.assertEqual(accounts.default_lock_dir(), os.path.join("x", "home", "locks"))


class CookiePayloadTests(unittest.TestCase):
    def test_accepts_known_shapes_and_normalizes_fields(self):
        entry = {"name": "a", "value": 1, "expirationDate": "12.7", "http_only": 1, "same_site": "Lax"}
        for payload in ([entry], {"cookies": [entry]}, {"Cookie": [entry]}, entry):
            cookie = accounts.normalize_cookie_payload(payload)[0]
            self.assertEqual((cookie["value"], cookie["expires"], cookie["httpOnly"], cookie["sameSite"]),
                             ("1", 12, True, "Lax"))

    def test_rejects_bad_payloads(self):
        for payload in ({"x": 1}, "text", [1], [{"name": "", "value": "v"}]):
            with self.assertRaises(RuntimeError):
                accounts.normalize_cookie_payload(payload)

    def test_profile_keys_cover_stream_device_and_live_settings(self):
        for key in ("title", "device_id", "devices", "allow_gifts", "review_flagged",
                    "heartbeat_signature_reuse_seconds"):
            self.assertIn(key, accounts.PROFILE_KEYS)

    def test_heartbeat_signature_reuse_reads_only_known_choices(self):  # spec 002 D2
        for value, expected in ((0, 0), (30, 30), (60, 60), (None, 0), (45, 0), ("30", 0), ("abc", 0), (True, 0)):
            self.assertEqual(accounts.heartbeat_signature_reuse_seconds(value), expected, value)


class StatsSourceTests(AccountsTestBase):
    def test_reads_only_known_sources_and_defaults_to_socket(self):  # spec 004 D3
        for value, expected in (("socket", "socket"), ("poll", "poll"), (None, "socket"),
                                ("abc", "socket"), (1, "socket")):
            self.assertEqual(accounts.stats_source(value), expected, value)
        self.assertIn("stats_source", accounts.PROFILE_KEYS)

    def test_profile_round_trip_keeps_stats_source(self):
        account = self.store.create()
        self.store.update_profile(account["id"], stats_source="poll")
        self.store.update_profile(account["id"], title="t")
        self.assertEqual(self.store.load_profile(account["id"])["stats_source"], "poll")


class HeartbeatReuseProfileTests(AccountsTestBase):
    def test_profile_round_trip_keeps_reuse_seconds(self):
        account = self.store.create()
        self.store.update_profile(account["id"], heartbeat_signature_reuse_seconds=30)
        self.store.update_profile(account["id"], title="t")
        self.assertEqual(self.store.load_profile(account["id"])["heartbeat_signature_reuse_seconds"], 30)


if __name__ == "__main__":
    unittest.main()
