"""Per-account HTTP (CONNECT) proxy: parsing, masking and attaching it to HTTP sessions (spec 005).

Stored form is ``ip:port`` or ``ip:port:user:pass``. The password may contain ``:``. Error messages
and ``mask`` never include the credentials.
"""
import re
from urllib.parse import quote

# ASCII only: curl/urllib/websockets echo the whole proxy URL (password included) when they cannot parse the host.
# Labels separated by single dots: libcurl echoes the URL for hosts like "." or "a..".
_HOST = re.compile(r"(?:[A-Za-z0-9_-]+\.)*[A-Za-z0-9_-]+\.?")

_active = ""


def parse(text):
    if text is None:
        return ""
    if not isinstance(text, str):
        raise ValueError("Proxy must be text")
    text = text.strip()
    if not text:
        return ""
    parts = text.split(":", 3)
    if len(parts) not in (2, 4):
        raise ValueError("Proxy must be ip:port or ip:port:user:pass")
    host, port = parts[0], parts[1]
    if not _HOST.fullmatch(host):
        raise ValueError("Proxy host is invalid")
    if not (port.isascii() and port.isdigit()) or not 1 <= int(port) <= 65535:
        raise ValueError("Proxy port must be a number from 1 to 65535")
    if len(parts) == 4 and not parts[2]:
        raise ValueError("Proxy user is empty")
    return text


def to_url(text):
    text = parse(text)
    if not text:
        return ""
    parts = text.split(":", 3)
    auth = f"{quote(parts[2], safe='')}:{quote(parts[3], safe='')}@" if len(parts) == 4 else ""
    return f"http://{auth}{parts[0]}:{parts[1]}"


def mask(text):
    try:
        text = parse(text)
    except ValueError:
        return "invalid proxy"
    return ":".join(text.split(":", 3)[:2]) if text else ""


def set_active(text):
    """Default proxy for every session this process creates (one account per agent / per panel binding)."""
    global _active
    _active = text  # kept even when invalid: active_url() re-parses and raises, so nothing goes direct
    parse(text)


def active_url():
    return to_url(_active)


def check_exit_ip(text, timeout=10):
    """Exit IP seen by an HTTPS server when going through ``text`` ('' = direct). Errors never carry the proxy URL."""
    import ipaddress
    import requests
    try:
        with requests.Session() as session:
            session.trust_env = False
            apply(session, text)
            response = session.get("https://api.ipify.org?format=json", timeout=timeout)
            response.raise_for_status()
            return str(ipaddress.ip_address(response.json()["ip"]))
    except requests.exceptions.ProxyError as exc:
        failure = f"Proxy connection failed ({type(exc).__name__})"
    except Exception as exc:
        failure = f"IP check failed ({type(exc).__name__})"
    raise RuntimeError(failure)  # outside except (BUG-001): no __context__ whose frames hold the password


def apply(session, text=None):
    """Attach a proxy. ``None`` = process default; ``''`` = direct for this session even if a default exists."""
    url = active_url() if text is None else to_url(text)
    if url:
        session.proxies = {"http": url, "https": url, "all": url}
        session.trust_env = False  # requests lets HTTPS_PROXY from the environment override session.proxies
    elif text is not None:
        session.proxies = {}
    return session
