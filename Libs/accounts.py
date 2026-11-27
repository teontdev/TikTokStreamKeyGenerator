"""Account registry, per-account profile/agent state, legacy migration and locks.

Layout under the data directory ``root`` (spec 001, 3.1)::

    accounts.json                    registry
    accounts/<id>/profile.json       per-account settings (written by the panel)
    accounts/<id>/agent_state.json   Telegram state (written by the agent only)
    accounts/<id>/cookies.json
    accounts/_removed/               removed accounts, kept for manual recovery
"""
import json
import os
import shutil
import uuid
from datetime import datetime

from PySide6.QtCore import QLockFile

from Libs import app_paths
from Libs.client_profiles import device_records
from Libs.live_settings import LiveSettings

PROFILE_KEYS = (
    "title", "game_tag_id", "hashtag_id", "priority_region", "generate_replay",
    "close_room_when_close_stream", "age_restricted",
    *LiveSettings.from_config({}).as_config().keys(),
    "device_type", "devices", "device_id", "install_id", "dual_layout_supported",
    "chat_notification_sound",
)
GLOBAL_KEYS = ("rapidapi_key", "signer_api_url", "suppress_donation_reminder", "ui",
               "last_account_id", "telegram_enabled", "telegram_chat_id")
FIRST_PROXY_PORT = 19350


class AccountStoreError(RuntimeError):
    pass


def normalize_cookie_payload(payload):
    if isinstance(payload, dict):
        if isinstance(payload.get("cookies"), list):
            payload = payload["cookies"]
        elif isinstance(payload.get("Cookie"), list):
            payload = payload["Cookie"]
        elif "name" in payload and "value" in payload:
            payload = [payload]
        else:
            raise RuntimeError("JSON file does not look like a cookies export.")

    if not isinstance(payload, list):
        raise RuntimeError("Cookies JSON must be a list of cookie objects.")

    cookies = []
    for index, cookie in enumerate(payload, 1):
        if not isinstance(cookie, dict):
            raise RuntimeError(f"Cookie entry #{index} is not an object.")

        name = cookie.get("name")
        value = cookie.get("value")
        if name in (None, "") or value is None:
            continue

        entry = dict(cookie)
        entry["name"] = str(name)
        entry["value"] = str(value)

        if "expires" not in entry:
            for key in ("expirationDate", "expiry", "expiration_date"):
                if key in entry:
                    try:
                        entry["expires"] = int(float(entry[key]))
                    except (TypeError, ValueError):
                        pass
                    break

        if "httpOnly" not in entry and "http_only" in entry:
            entry["httpOnly"] = bool(entry.get("http_only"))
        if "sameSite" not in entry and "same_site" in entry:
            entry["sameSite"] = entry.get("same_site")

        cookies.append(entry)

    if not cookies:
        raise RuntimeError("No usable cookies with name/value fields were found.")

    return cookies


def load_cookie_entries(path):
    with open(path, "r", encoding="utf-8-sig") as file:
        payload = json.load(file)
    return normalize_cookie_payload(payload)


def _read_json_dict(path):
    """Return the JSON object at ``path``, or {} when missing/corrupt."""
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class AccountStore:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.registry_path = os.path.join(self.root, "accounts.json")

    # -- registry -------------------------------------------------------
    def load(self):
        try:
            with open(self.registry_path, encoding="utf-8") as file:
                data = json.load(file)
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            raise AccountStoreError(f"Could not read {self.registry_path}: {exc}") from exc
        accounts = data.get("accounts") if isinstance(data, dict) else None
        if not isinstance(accounts, list) or any(not isinstance(a, dict) or not a.get("id") for a in accounts):
            raise AccountStoreError(f"{self.registry_path} has an unexpected structure.")
        return accounts

    def _save(self, accounts):
        app_paths.atomic_write_json(self.registry_path, {"version": 1, "accounts": accounts})

    def get(self, account_id):
        return next((a for a in self.load() if a["id"] == account_id), None)

    @staticmethod
    def next_proxy_port(accounts):
        used = set()
        for account in accounts:
            port = account.get("proxy_port")
            if isinstance(port, int):
                used.update((port, port + 1))
        port = FIRST_PROXY_PORT
        while port in used or port + 1 in used:
            port += 2
        return port

    def _new_account(self, accounts, label="", username="", user_id=""):
        account_id = uuid.uuid4().hex[:12]
        return {
            "id": account_id,
            "label": label or f"Account {len(accounts) + 1}",
            "username": username,
            "user_id": user_id,
            "cookies_path": f"accounts/{account_id}/cookies.json",
            "proxy_port": self.next_proxy_port(accounts),
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }

    def create(self, *, label="", username="", user_id="", cookies_source=None):
        accounts = self.load()
        if cookies_source:
            load_cookie_entries(cookies_source)  # validate before touching the disk
        account = self._new_account(accounts, label, username, user_id)
        os.makedirs(self.account_dir(account["id"]), exist_ok=True)
        if cookies_source:
            shutil.copy2(cookies_source, os.path.join(self.account_dir(account["id"]), "cookies.json"))
        self._save([*accounts, account])
        return account

    def update(self, account_id, **fields):
        accounts = self.load()
        for account in accounts:
            if account["id"] == account_id:
                account.update(fields)
                self._save(accounts)
                return account
        raise AccountStoreError(f"Unknown account: {account_id}")

    def remove(self, account_id):
        accounts = self.load()
        remaining = [a for a in accounts if a["id"] != account_id]
        if len(remaining) == len(accounts):
            raise AccountStoreError(f"Unknown account: {account_id}")
        self._save(remaining)
        source = self.account_dir(account_id)
        if os.path.isdir(source):
            removed = os.path.join(self.root, "accounts", "_removed")
            os.makedirs(removed, exist_ok=True)
            shutil.move(source, os.path.join(removed, f"{account_id}-{datetime.now():%Y%m%d%H%M%S}"))

    # -- cookies paths --------------------------------------------------
    def cookies_path(self, account):
        path = account.get("cookies_path") or f"accounts/{account['id']}/cookies.json"
        return os.path.normpath(path if os.path.isabs(path) else os.path.join(self.root, path))

    def relative_cookies_path(self, path):
        absolute = os.path.abspath(path)
        try:
            inside = os.path.commonpath([self.root, absolute]) == self.root
        except ValueError:  # different drives
            inside = False
        if not inside:
            return absolute
        return os.path.relpath(absolute, self.root).replace(os.sep, "/")

    # -- per-account files ---------------------------------------------
    def account_dir(self, account_id):
        return os.path.join(self.root, "accounts", account_id)

    def profile_path(self, account_id):
        return os.path.join(self.account_dir(account_id), "profile.json")

    def load_profile(self, account_id):
        return _read_json_dict(self.profile_path(account_id))

    def save_profile(self, account_id, data):
        app_paths.atomic_write_json(self.profile_path(account_id), data)

    def update_profile(self, account_id, **fields):
        profile = self.load_profile(account_id)
        profile.update(fields)
        self.save_profile(account_id, profile)
        return profile

    def agent_state_path(self, account_id):
        return os.path.join(self.account_dir(account_id), "agent_state.json")

    def load_agent_state(self, account_id):
        return _read_json_dict(self.agent_state_path(account_id))

    def save_agent_state(self, account_id, data):
        app_paths.atomic_write_json(self.agent_state_path(account_id), data)

    # -- migration ------------------------------------------------------
    def ensure_migrated(self, config_path, default_cookies_path):
        if os.path.exists(self.registry_path):
            return self.load()
        config = _read_json_dict(config_path)
        if not config:
            self.create()
            return self.load()
        account = self._new_account([])
        cookies = os.path.expanduser(str(config.get("cookies_path") or "").strip()) or default_cookies_path
        if not os.path.isabs(cookies):  # the old app resolved relative paths against the data dir
            cookies = os.path.join(self.root, cookies)
        account["cookies_path"] = self.relative_cookies_path(cookies)
        profile = {key: config[key] for key in PROFILE_KEYS if key in config}
        try:
            profile["devices"] = device_records(config)
        except (ValueError, TypeError):
            profile["devices"] = {}
        # The registry is written last: its existence marks the migration as complete,
        # so a failure above is simply retried on the next start.
        self.save_profile(account["id"], profile)
        self._save([account])
        return [account]


def default_lock_dir():
    return os.path.join(app_paths.app_home_dir(), "locks")


class AccountLock:
    """Cross-process lock held by an agent (name=account id) or the panel (name="panel")."""

    def __init__(self, lock_dir, name):
        os.makedirs(lock_dir, exist_ok=True)
        self._lock = QLockFile(os.path.join(lock_dir, f"{name}.lock"))
        self._lock.setStaleLockTime(0)

    def acquire(self):
        return self._lock.tryLock(0)

    def release(self):
        self._lock.unlock()

    @staticmethod
    def is_locked_elsewhere(lock_dir, name):
        probe = AccountLock(lock_dir, name)
        if probe.acquire():
            probe.release()
            return False
        return True
