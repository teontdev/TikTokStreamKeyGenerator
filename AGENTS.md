# AGENTS.md

## Agent memory index

- `BUG-001` | resolved | telegram, logging, secrets | Never log exception text or URLs from Telegram calls (they contain the bot token) | [details](docs/agent-memory/bugs/BUG-001-telegram-token-in-exceptions.md)
- `BUG-002` | resolved | qt, timer, gui | Defer window calls with `gui_tasks.single_shot(owner, ...)`, never bare `QTimer.singleShot` + lambda | [details](docs/agent-memory/bugs/BUG-002-qtimer-singleshot-destroyed-window.md)
