---
description: Lint, format-check and test ai-governor, then smoke-test the CLI and panel
---

Check that the current state of ai-governor works. Run each step even if an earlier one fails,
then report a short pass/fail table and the exact failing output for anything that failed.

1. Lint: `.venv/Scripts/ruff.exe check .`
2. Format: `.venv/Scripts/ruff.exe format --check .`
3. Tests: `.venv/Scripts/python.exe -m pytest -q`
4. CLI imports and runs: `.venv/Scripts/python.exe -m aigovernor --help`
5. Panel renders: start `.venv/Scripts/python.exe scripts/demo_panel.py --scenario active --port 8098`
   in the background, fetch `http://127.0.0.1:8098/` and `http://127.0.0.1:8098/api/status`,
   confirm both return 200 and the status JSON has `label` and `override` keys, then stop
   that process by its own PID only.

Never run `aigov stop` or `aigov run`, and never touch a governor already running on this
machine (the user's own one listens on port 8099). Step 5 uses the demo server only.

If a step fails because of the change being worked on, say what to fix. Don't fix it unless
asked: this command only reports.
