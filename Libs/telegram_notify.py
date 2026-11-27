"""Telegram alerts (spec 001, 3.8). Called by the background agent; the panel only sends the test message.

The bot token is read from the build-time ``_telegram_secret`` module and is used only to build the request
URL inside ``_call``. No exception, log line or message produced here may contain the token or that URL.
"""
import socket
import threading
import time
from datetime import datetime

import requests

from Libs import app_paths

API_BASE = "https://api.telegram.org"
MAX_MESSAGE_CHARS = 4000
MAX_RETRY_AFTER_SECONDS = 30


class TelegramError(Exception):
    """A failure whose text is safe to show or log (never the token or the request URL)."""


def bot_token():
    try:
        from _telegram_secret import TELEGRAM_BOT_TOKEN
    except Exception:  # missing in builds made without the secret file
        return ""
    return str(TELEGRAM_BOT_TOKEN or "").strip()


def is_configured():
    return bool(bot_token())


def hostname():
    try:
        return socket.gethostname() or "?"
    except OSError:
        return "?"


def log_line(text):
    """Append to ``logs/telegram.log``; logging must never raise into the caller."""
    try:
        import os
        path = os.path.join(app_paths.logs_dir(), "telegram.log")
        with open(path, "a", encoding="utf-8") as file:
            file.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")
    except Exception:
        pass


# -- transport -------------------------------------------------------------------------------
def _call(method, payload, timeout):
    """POST ``method``; return the ``result`` of a successful reply. Retries once on HTTP 429."""
    token = bot_token()
    if not token:
        raise TelegramError("This build has no Telegram bot token.")
    url = f"{API_BASE}/bot{token}/{method}"
    failure = ""
    for attempt in (0, 1):
        response, failure = None, ""
        try:
            response = requests.post(url, json=payload, timeout=timeout)
        except requests.RequestException as exc:
            failure = f"{type(exc).__name__} while contacting Telegram"  # str(exc) can contain the URL
        if response is None:
            break
        try:
            data = response.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if response.status_code == 200 and data.get("ok"):
            return data.get("result")
        description = str(data.get("description") or "").replace(token, "***")
        failure = f"Telegram HTTP {response.status_code}: {description}".rstrip(": ")
        if response.status_code == 429 and attempt == 0:
            retry_after = (data.get("parameters") or {}).get("retry_after", 1)
            try:
                wait = min(max(float(retry_after), 0), MAX_RETRY_AFTER_SECONDS)
            except (TypeError, ValueError):
                wait = 1
            time.sleep(wait)
            continue
        break
    raise TelegramError(failure or "Telegram request failed")


def send_message(chat_id, text, *, timeout=10):
    _call("sendMessage", {"chat_id": str(chat_id), "text": _clip(str(text)), "disable_web_page_preview": True}, timeout)


def send_async(chat_id, text):
    """Fire and forget; a failure is written to ``telegram.log``."""
    def run():
        try:
            send_message(chat_id, text)
        except TelegramError as exc:
            log_line(f"send failed: {exc}")
        except Exception as exc:  # never let a worker thread print a traceback that could hold the URL
            log_line(f"send failed: {type(exc).__name__}")

    threading.Thread(target=run, daemon=True, name="telegram-send").start()


def fetch_recent_chats(timeout=10):
    """``[(chat_id, display name)]`` from the bot's pending updates, newest first, without duplicates."""
    updates = _call("getUpdates", {"limit": 100, "offset": -100,
                                   "allowed_updates": ["message", "edited_message", "channel_post", "my_chat_member"]},
                    timeout) or []
    chats, seen = [], set()
    for update in reversed(updates if isinstance(updates, list) else []):
        if not isinstance(update, dict):
            continue
        chat = next((update[key].get("chat") for key in ("message", "edited_message", "channel_post", "my_chat_member")
                     if isinstance(update.get(key), dict) and isinstance(update[key].get("chat"), dict)), None)
        if not chat or chat.get("id") in (None, "") or str(chat["id"]) in seen:
            continue
        seen.add(str(chat["id"]))
        name = (chat.get("title") or chat.get("username")
                or " ".join(part for part in (chat.get("first_name"), chat.get("last_name")) if part) or str(chat["id"]))
        chats.append((str(chat["id"]), str(name)))
    return chats


# -- pure helpers ----------------------------------------------------------------------------
def violation_record_id(record):
    if not isinstance(record, dict):
        return ""
    punish = record.get("punish_info") or {}
    return str(record.get("violation_id_str") or record.get("violation_id")
               or punish.get("punish_record_id_str") or punish.get("punish_record_id") or "")


def select_new_violations(records, summaries, notified_ids, id_func=violation_record_id):
    """``[(id, summary)]`` for records that have an ID and were not notified yet (summaries share the records' order)."""
    notified, chosen = {str(item) for item in notified_ids or ()}, []
    summaries = list(summaries or [])
    for index, record in enumerate(records or []):
        record_id = str(id_func(record) or "")
        if not record_id or record_id in notified:
            continue
        notified.add(record_id)
        summary = str(summaries[index]) if index < len(summaries) and summaries[index] else "Vi phạm mới"
        chosen.append((record_id, summary))
    return chosen


def restricted_details(safety):
    """``(restricted, detail lines)`` or ``None`` when this poll carried no ``create_info`` (not evaluated)."""
    create = ((safety or {}).get("raw") or {}).get("create_info")
    keys = ("ban_status", "advanced_live_ban_status", "block_status", "golive_locale_restricted")
    if not isinstance(create, dict) or not any(key in create for key in keys):
        return None  # empty, or an error payload such as {"message": ...}: not an evaluation
    ban_status = create.get("ban_status") or {}
    advanced = create.get("advanced_live_ban_status") or {}
    block_status = create.get("block_status", 0)
    blocked = block_status not in (0, "0", None, "")
    locale = bool(create.get("golive_locale_restricted", False))
    ban = bool(ban_status.get("is_ban"))
    advanced_ban = bool(advanced.get("is_ban"))
    lines = []
    if ban:
        lines.append("Bị cấm phát live (ban)")
    if advanced_ban:
        lines.append("Bị cấm nâng cao (advanced ban)")
    if blocked:
        lines.append(f"block_status: {block_status}")
    if locale:
        lines.append("Giới hạn khu vực (golive_locale_restricted)")
    return (ban or advanced_ban or blocked or locale), lines


def _clip(text):
    return text if len(text) <= MAX_MESSAGE_CHARS else text[:MAX_MESSAGE_CHARS - 1] + "…"


def _stamp(host, now):
    return [f"Máy: {host}", f"Thời gian: {(now or datetime.now()):%Y-%m-%d %H:%M:%S}"]


def format_violation_message(label, host, items, room_id, now=None):
    lines = [f"⚠️ VI PHẠM MỚI — {label}", *_stamp(host, now), *(f"- {item}" for item in items), f"Room: {room_id or '-'}"]
    return _clip("\n".join(lines))


def format_restricted_message(label, host, details, now=None):
    return _clip("\n".join([f"⛔ ACCOUNT BỊ HẠN CHẾ — {label}", *_stamp(host, now), *(f"- {line}" for line in details)]))


def format_remote_end_message(label, host, room_id, message, now=None):
    return _clip("\n".join([f"🔴 LIVE BỊ TIKTOK KẾT THÚC — {label}", *_stamp(host, now), f"Room: {room_id or '-'}",
                            str(message or "")]))
