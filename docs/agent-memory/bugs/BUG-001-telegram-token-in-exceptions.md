# BUG-001: Telegram token leaks through exceptions and library logs

- Status: resolved
- Type: bug
- Scope: `Libs/telegram_notify.py`, `Libs/stream_agent.py`
- Created: 2026-11-27
- Related: `tests/test_telegram_notify.py`

## Symptom

The Telegram bot token is part of the Bot API URL. `requests` exceptions and urllib3 retry warnings include that URL, so a failed send could write the token into `logs/telegram.log` or `agent_<id>.log`.

## Root cause

`requests` embeds the full URL in exception text, and urllib3 logs it at WARNING level. Found by the security-auditor during spec 001 / T10.

## Rule

Never put an exception's text or the URL into logs, UI or messages when it came from a Telegram call. `_call` re-raises `TelegramError` without the URL, outside the `except` block, and the agent sets the `urllib3` logger to ERROR. Show status labels as plain text.

## Verification

- `scripts/run_tests.py test_telegram_notify`
- After any Telegram change, search `logs/` for the token after a failed send.
