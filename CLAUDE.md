# ai-governor

A Windows service that gives the GPU to a local AI model when nobody else needs it, and takes it
away fast when a game, another AI tool or a person with priority does. Public repo, MIT.

## Commands

- Set up: `python -m venv .venv` then `.venv\Scripts\pip install -e ".[dev]"`
- Test: `.venv/Scripts/python.exe -m pytest -q` (58 tests, about 1 s, no GPU or game needed)
- Lint and format: `.venv/Scripts/ruff.exe check .` and `.venv/Scripts/ruff.exe format .`
  (a hook runs both on every edited .py file)
- Check it all: `/verify`
- Panel with sample data: `.venv/Scripts/python.exe scripts/demo_panel.py --scenario active --port 8098`
  (scenarios: active, game, priority, mine)

## Where things live

- `aigovernor/decide.py`: the rules, as one pure function. Change what wins here, test first in
  `tests/test_decide.py`.
- `aigovernor/service.py`: the poll loop. Whole cycles are tested with fakes in `tests/test_service.py`.
- `aigovernor/workloads.py`: process / lmstudio / comfyui / ollama workloads.
- `aigovernor/panel.py` + `panel.html`: the local web panel on 127.0.0.1.
- `aigovernor/winapi.py`: PDH GPU counters and the WTS session list.
- State lives in `%LOCALAPPDATA%\ai-governor`, or `$AIGOV_HOME` when set.

## Rules

- Only ever act on processes owned by the account the governor runs as.
- The game path must stay fast: no waits or graceful shutdowns before freeing the GPU.
- Fail soft: a bad counter or a failing workload logs and carries on. Broad excepts are allowed
  on purpose (ruff BLE001 is off).
- No secrets in config: webhook URLs and keys come from environment variables.
- Panel writes must keep the Host check and the `X-Governor: 1` header check.

## Mistakes to avoid

- **The user runs a real governor on this PC** (port 8099, managing a llama-server on :8081).
  Never stop it, restart it or point tests at it. For live tests use a throwaway
  `AIGOV_HOME`, another port (e.g. 8199) and stand-in processes, then kill only those PIDs.
- Matching processes by name alone hits unrelated programs (Opera, other pythons). Match on the
  exe name plus an exact argv marker.
- When the state stays the same but the reason changes (e.g. force-all), the reason must still
  update.
- This repo is public: never commit real account names, other people's names, paths under
  `C:\Users\...`, or `config.json` / state files. Sample data uses "Alex" and "Qwen3 14B".
- Screenshots: headless Edge silently writes nothing. Use Chrome:
  `chrome --headless=new --window-size=W,H --virtual-time-budget=3000 --screenshot=out.png URL`.
- Commit as `prathamplaystore <270572423+prathamplaystore@users.noreply.github.com>`.

New rules get here only with the user's OK: propose each as `You: confirm CLAUDE.md rule: ...`
in `TODOS.md` and ask. On yes, add it here and remove the to-do; on no, just remove it.
`TODOS.md` is gitignored in this public repo, so it stays local.
