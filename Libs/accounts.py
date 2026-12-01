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
    "chat_notification_sound", "heartbeat_signature_reuse_seconds",
    "stats_source",
)
STATS_SOURCES = ("socket", "poll")  # spec 004 D3: socket is the default
HEARTBEAT_SIGNATURE_REUSE_CHOICES = (0, 30, 60)  # spec 002 D2: experiment, off by default


def heartbeat_signature_reuse_seconds(value):
    """Profile value -> 0/30/60; anything else (missing, 45, "abc") means off."""
    return value if type(value) is int and value in HEARTBEAT_SIGNATURE_REUSE_CHOICES else 0


def stats_source(value):
    """Profile value -> "socket"/"poll"; anything else (missing, 1, "abc") means socket."""
    return value if value in STATS_SOURCES else "socket"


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

    def net_proxy_for_cookies(self, path):
        """Proxy of the account owning this cookies file: '' = no proxy, None = no account owns it."""
        if not path:
            return None
        target = os.path.normcase(os.path.abspath(path))
        found = {account.get("net_proxy") or "" for account in self.load()
                 if os.path.normcase(os.path.abspath(self.cookies_path(account))) == target}
        if len(found) > 1:  # spec 005 D4: owners disagree, so refuse rather than maybe going direct
            raise AccountStoreError("Several accounts share this cookies file with different proxies.")
        return found.pop() if found else None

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


def copy_data_dir(src_root, dst_root):
    """Copy the whole data directory to ``dst_root`` (spec 001, 3.9). ``src_root`` is never modified.

    Never overwrites: a destination that already holds config.json, accounts.json, campaign_views.json or a
    non-empty accounts/ is refused. Cookies kept outside ``accounts/<id>/`` are pulled into
    ``dst/accounts/<id>/cookies.json`` and the copied registry is updated to match. Only the files this call
    wrote are re-read as JSON; on any failure just what this call created is removed, so a retry starts clean.
    """
    src_root, dst_root = os.path.abspath(src_root), os.path.abspath(dst_root)
    if os.path.normcase(src_root) == os.path.normcase(dst_root):
        raise AccountStoreError("The new data folder is the current one.")
    dst_accounts = os.path.join(dst_root, "accounts")
    for name in ("config.json", "accounts.json", "campaign_views.json"):
        if os.path.exists(os.path.join(dst_root, name)):
            raise AccountStoreError(f"{dst_root} already contains {name}; it was not changed.")
    if os.path.isdir(dst_accounts) and os.listdir(dst_accounts):
        raise AccountStoreError(f"{dst_root} already contains accounts; it was not changed.")
    created, written = [], []

    def copy_file(source, target):
        shutil.copy2(source, target)
        written.append(target)

    try:
        os.makedirs(dst_root, exist_ok=True)
        for name in ("config.json", "accounts.json", "campaign_views.json"):
            source = os.path.join(src_root, name)
            if os.path.isfile(source):
                created.append(os.path.join(dst_root, name))
                copy_file(source, created[-1])
        src_accounts = os.path.join(src_root, "accounts")
        if os.path.isdir(src_accounts):
            if not os.path.exists(dst_accounts):
                created.append(dst_accounts)
            shutil.copytree(src_accounts, dst_accounts, dirs_exist_ok=True, copy_function=copy_file,
                            ignore=shutil.ignore_patterns("_staging"))
        written.extend(_gather_outside_cookies(src_root, dst_root))
        for path in written:
            if path.endswith(".json"):
                try:
                    with open(path, encoding="utf-8-sig") as file:
                        json.load(file)
                except (OSError, ValueError) as exc:
                    raise AccountStoreError(f"Copied file {path} could not be read back: {exc}") from exc
    except BaseException:
        for path in reversed(created):
            shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) else _remove_quietly(path)
        raise


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _gather_outside_cookies(src_root, dst_root):
    """Pull cookies kept outside ``accounts/<id>/`` into the copy; returns the files it wrote."""
    registry = os.path.join(dst_root, "accounts.json")
    if not os.path.isfile(registry):
        return []
    with open(registry, encoding="utf-8") as file:
        data = json.load(file)
    written = []
    for account in data.get("accounts", []) if isinstance(data, dict) else []:
        raw = account.get("cookies_path") or ""
        if not raw or not account.get("id"):
            continue
        source = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(src_root, raw))
        own_dir = os.path.normpath(os.path.join(src_root, "accounts", account["id"]))
        inside = os.path.normcase(source).startswith(os.path.normcase(own_dir) + os.sep)
        if not os.path.isfile(source):
            continue
        relative = f"accounts/{account['id']}/cookies.json"
        if inside:
            # an absolute path into the old folder would keep pointing there after the move
            if os.path.isabs(raw):
                account["cookies_path"] = relative if os.path.basename(source).lower() == "cookies.json" else                     f"accounts/{account['id']}/" + os.path.relpath(source, own_dir).replace(os.sep, "/")
            continue
        target_dir = os.path.join(dst_root, "accounts", account["id"])
        os.makedirs(target_dir, exist_ok=True)
        shutil.copy2(source, os.path.join(target_dir, "cookies.json"))
        written.append(os.path.join(target_dir, "cookies.json"))
        account["cookies_path"] = relative
    app_paths.atomic_write_json(registry, data)
    written.append(registry)
    return written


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
