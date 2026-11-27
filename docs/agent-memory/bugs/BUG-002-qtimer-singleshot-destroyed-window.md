# BUG-002: QTimer.singleShot on a destroyed window crashes Qt

- Status: resolved
- Type: bug
- Scope: `TiktokStreamKeyGenerator.py`, `Libs/gui_tasks.py`, Qt timers
- Created: 2026-11-27
- Related: `tests/test_gui_responsiveness.py`, spec 002 / T2

## Symptom

`test_gui_responsiveness` died with "Windows fatal exception: access violation" in an unrelated later test. This happened after `sync_audience_safety_timer` started scheduling `QTimer.singleShot(0, lambda: self.refresh_audience_safety(...))`.

## Root cause

A bare `QTimer.singleShot` with a Python lambda is not tied to the window. If the window is destroyed before the event loop runs (each test builds and drops a window), the callback still fires and touches deleted C++ widgets.

## Rule

To defer a call on a window, use `single_shot(owner, delay, callback)` from `Libs/gui_tasks.py`. The timer it creates is owned by that window, so it never fires after the window is destroyed. Never use bare `QTimer.singleShot` with a lambda that captures `self`.

## Verification

- Run `scripts/run_tests.py test_gui_responsiveness`. It must finish with no fatal exception.
- `rg "QTimer.singleShot" TiktokStreamKeyGenerator.py Libs` should show no new uses that capture `self`.
