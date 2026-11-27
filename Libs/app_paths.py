"""Writable filesystem locations shared by the GUI and the SEI-proxy child
processes.

The app keeps its data (config, cookies, logs, caches) next to the
executable on Windows/Linux. macOS .app bundles put the executable inside
<App>.app/Contents/MacOS, which is not a durable, writable location — the
bundle is replaced on every app update and can be read-only — so user data
goes to ~/Library/Application Support/TiktokStreamKeyGenerator instead.

The config/accounts data directory can be redirected (e.g. to OneDrive) by a
pointer file, data_location.json, kept next to the executable (app_home_dir()).
Logs always stay in app_home_dir() so they are never synced.

Every Libs module that writes to disk (rapidapi_quota, XFrameSign, signers)
resolves its paths through logs_dir() so the GUI process and the packaged
proxy children agree on the same locations.
"""
import json
import os
from pathlib import Path
import sys
import time


DATA_LOCATION_FILENAME = "data_location.json"


def is_frozen_build() -> bool:
    return bool(getattr(sys, "frozen", False) or globals().get("__compiled__"))


def is_macos_app_bundle() -> bool:
    return sys.platform == "darwin" and is_frozen_build()


def app_home_dir() -> str:
    if is_macos_app_bundle():
        base = os.path.join(
            os.path.expanduser("~"),
            "Library",
            "Application Support",
            "TiktokStreamKeyGenerator",
        )
        try:
            os.makedirs(base, exist_ok=True)
            return base
        except OSError:
            pass
    if is_frozen_build():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_location_path() -> str:
    return os.path.join(app_home_dir(), DATA_LOCATION_FILENAME)


def configured_data_dir() -> str | None:
    try:
        with open(data_location_path(), encoding="utf-8") as file:
            value = json.load(file).get("data_dir")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(value, str) or not value.strip() or not os.path.isabs(value):
        return None
    return os.path.abspath(value)


def user_data_dir() -> str:
    # Never created here: an unmounted OneDrive must not turn into an empty data folder.
    return configured_data_dir() or app_home_dir()


def data_dir_available() -> tuple[bool, str]:
    path = user_data_dir()
    return os.path.isdir(path), path


def atomic_write_json(path: str, data, *, retries: int = 5, delay: float = 0.1) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=2)
        for attempt in range(retries + 1):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # OneDrive/antivirus may briefly lock the target
                if attempt == retries:
                    raise
                time.sleep(delay)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def set_configured_data_dir(path: str | None) -> None:
    if path is None:
        try:
            os.remove(data_location_path())
        except FileNotFoundError:
            pass
        return
    atomic_write_json(data_location_path(), {"data_dir": os.path.abspath(path)})


def config_path() -> str:
    return os.path.join(user_data_dir(), "config.json")


def read_signer_config() -> dict:
    preferred = Path(config_path())
    app_root = Path(__file__).resolve().parents[1]
    # Older and standalone signer callers may still use these locations.
    filename = preferred.name
    for path in (preferred, app_root / filename, app_root.parent / filename, Path(filename)):
        try:
            with path.open(encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def logs_dir() -> str:
    path = os.path.join(app_home_dir(), "logs")
    try:
        os.makedirs(path, exist_ok=True)
        return path
    except OSError:
        fallback = os.path.join(os.path.expanduser("~"), "TiktokStreamKeyGenerator-logs")
        os.makedirs(fallback, exist_ok=True)
        return fallback
