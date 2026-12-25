# ai-governor

**A GPU governor for local AI on a shared Windows PC.** Your local model gets the graphics card
whenever nobody else needs it, and steps aside the moment somebody does: a game, a render, another
AI tool, or another person signing in. It comes back on its own when they're done.

```
game starts ──> model killed in under a second ──> game closes ──> 10 min quiet ──> model back
```

No more alt-tabbing to stop a 12 GB model before you launch a game, and no more shouting
"is your AI thing running?" across the house.

![The ai-governor panel while the model is running](docs/img/panel-active.png)

| A game started | Someone with priority signed in | "GPU to me now" |
|---|---|---|
| ![Model stepped aside for Cyberpunk 2077](docs/img/panel-game.png) | ![Model off while Alex uses the PC](docs/img/panel-priority.png) | ![Priority block lifted for you](docs/img/panel-gpu-to-me.png) |

<sub>The panel follows your system's light or dark theme ([dark screenshot](docs/img/panel-active-dark.png)).
Screenshots use sample data from `scripts/demo_panel.py`.</sub>

## How it started

ai-governor began in **October 2026** on one home PC with one 16 GB graphics card, shared
between a local assistant model, a Steam library, ComfyUI image pipelines, LM Studio, and more
than one person.

The first version did one thing: kill the model when a game started, start it again after. Real
use kept teaching it new rules:

- **Other AI tools count too.** A second model loaded in LM Studio and the assistant would both
  spill out of graphics memory, so any program holding a lot of GPU memory became a trigger.
- **Tools that take turns are one episode.** An image pipeline handed the GPU between LM Studio
  and ComfyUI every 10 to 40 seconds: 824 triggers in one month, half under 35 seconds. Hence
  the "confirm, release, hold" rule below.
- **Don't spam.** One month logged 9,408 state rows, and a pause that flipped with every trigger
  logged 3,903 flips. Now you get a message only when the state itself changes.
- **People come first.** When someone else signs in to their own Windows account on the same PC,
  the GPU is theirs. Their programs are never touched; yours step aside.

It's shared now because the same fight happens on every gaming PC that also runs local AI, and
it should be much better than one person's setup. That's where you come in (see
[Help make it better](#help-make-it-better)).

## What gets the GPU, in order

| # | Situation | Result |
|---|---|---|
| 1 | Someone with **priority** is using the PC | Model off. Your other GPU work is stopped too. |
| 2 | **force-all** override | Model on, every rule below is off |
| 3 | **GPU to me now** override | Priority block lifted for you; model stays off |
| 4 | **pause** override | Model off |
| 5 | A **game**, **render app** or **other GPU program** is running | Model off |
| 6 | **wake** override | Model on (but anything in 5 still wins) |
| 7 | Something in 5 ended a moment ago | Model stays off for the quiet wait |
| 8 | Otherwise | Model on |

States are `ACTIVE` (model allowed), `YIELDED` (someone else has the GPU) and `PAUSED` (a person
said so). Overrides can have a timer (`30m`, `2h`) or last until you set `auto`.

**Games** are anything started from a game folder (`aigov init` finds them from Steam, Epic,
GOG, Xbox, Battle.net, EA, Ubisoft, Riot and Rockstar). **Render apps** are matched by name
(Blender, Resolve, Premiere, OBS, Unreal and more). **Other GPU programs** are anything holding
4 GB or more of graphics memory. It counts after two readings in a row, stays counted while it
holds 2.5 GB, and for 2 minutes after it lets go, so tools taking turns don't make the model
flap.

## Install

Windows 10 or 11 and Python 3.10 or newer.

```bash
pip install git+https://github.com/prathamplaystore/ai-governor
aigov init      # writes a config with your games and GPU size filled in
```

`init` prints where the config lives (`%LOCALAPPDATA%\ai-governor\config.json`). Open it and
switch on (`"enabled": true`) the workloads you use, then:

```bash
aigov check     # validates the config and shows what the governor can see right now
aigov run       # the service; the panel is at http://127.0.0.1:8099/
```

`aigov check` shows what the governor sees before you start it:

```text
config: C:\Users\you\AppData\Local\ai-governor\config.json
  workload 'My local model': process, primary, running: True
  workload 'LM Studio': lmstudio, secondary, stops on priority_user, running: True
  6 game folders
  GPU: 14.6 of 16.0 GB used; programs at or over 4.0 GB now:
    LM Studio.exe pid 55456: 12.5 GB
ok
```

and `aigov status` answers scripts and agents while it runs:

```json
{
 "state": "YIELDED",
 "reason": "GPU in use: GPU app LM Studio.exe",
 "triggers": ["GPU app LM Studio.exe"],
 "override": {"mode": "auto"},
 "gpu_blocked": null,
 "heartbeat_age_s": 0.1
}
```

### Start it at login

So it runs quietly in the background (`pythonw` has no console window):

```bash
schtasks /Create /TN "ai-governor" /SC ONLOGON /RL LIMITED /TR "pythonw -m aigovernor run"
```

Run this as yourself, not as administrator: the governor only ever touches processes owned by
the account it runs as.

## Workloads: what it controls

```json
"workloads": [
  {"name": "My local model", "type": "process", "role": "primary",
   "match": {"exe": "llama-server.exe", "cmdline_contains": "--port 8081"},
   "start": ["llama-server.exe", "-m", "C:\\models\\model.gguf", "--port", "8081", "-ngl", "99"],
   "vram_gb": 12},
  {"name": "LM Studio", "type": "lmstudio", "stop_on": ["priority_user"]},
  {"name": "ComfyUI",   "type": "comfyui",  "stop_on": ["priority_user", "game"]}
]
```

- **The primary** (at most one) is your always-on model. The governor starts it when the GPU is
  free and kills it the moment it isn't. A game shouldn't wait for a graceful unload. It is
  only started while `vram_gb` of graphics memory is free.
- **Secondaries** are never started, only stopped while one of their `stop_on` triggers is
  present: `game`, `render`, `gpu_app`, `priority_user`. Start them again yourself.

| type | stops by |
|---|---|
| `process` | killing a program you name (exe name, optionally part of its command line) |
| `lmstudio` | `lms unload --all` |
| `comfyui` | interrupting the job, clearing the queue, freeing its models |
| `ollama` | unloading every loaded model |

A workload's own GPU use never triggers its own stop, and the primary's GPU use never counts as
"another GPU program".

## People with priority

List Windows account names in `priority_users` (or add them in the panel). While one of those
accounts is at the PC, or switched away for less than `priority_away_minutes` (default 2 hours,
so a session left open for days doesn't hold the GPU forever), **your** account uses no local
GPU:

- the primary is stopped and kept off, even through `force-all`;
- every workload with `priority_user` in `stop_on` is stopped, and stopped again every 30 seconds,
  so a model someone loads later is cleared too;
- any other program of yours holding a lot of GPU memory is reported to you, not killed;
- `gpu_blocked.json` appears in the governor's folder, so your agents can check before loading.

**The other person's programs are never touched.** If they need to finish something of yours,
`aigov mine` ("GPU to me now") lifts the block for you until `aigov auto`.

## Controls

| Command | Does |
|---|---|
| `aigov pause [30m]` | model off (no time given: until `auto`) |
| `aigov wake [60m]` | model on now, skipping the quiet wait; games still win |
| `aigov force-all [30m]` | model on, every rule off except people with priority |
| `aigov mine` | GPU to me now: lifts the priority block, keeps the model off |
| `aigov auto [--now]` | back to the rules; `--now` skips the quiet wait (alias `give-back`) |
| `aigov status` | JSON for scripts and agents |
| `aigov games --save` | find installed games again |
| `aigov stop` | stop the service |

The **panel** at `http://127.0.0.1:8099/` has the same overrides plus the live picture: every
program using graphics memory and how it counts, your workloads, who has priority and whether
they're here, and recent events. Under the state it says **why**, in plain words, **what happens
next**, and **when**, with a countdown where there is one ("Override is Auto, but Cyberpunk 2077
is running; games always win. Next: the model starts 10 min after the game closes"). Set
`model_load_seconds` to your model's load time to make that countdown accurate.

**Empty GPU now** (panel only) stops every workload at once, even one you're using: the model,
LM Studio and Ollama models, and ComfyUI's running job and queue. Games and other programs are
listed, never closed. Then your override takes over without the usual wait: Auto brings the
model back in about a minute, while GPU to me and Pause keep it off. It asks before it runs. You can ignore a GPU program, add or remove people with
priority, and rescan games from it. It only listens on 127.0.0.1, and its write requests need a
header no other website can send.

## Notifications, with your own keys

The governor messages you when the model steps aside, pauses or comes back, and when someone
with priority signs in or leaves. Nothing is sent anywhere unless you set it up:

```json
"notify": {"webhook_url_env": "AIGOV_WEBHOOK", "command": []}
```

- **Webhook:** it POSTs `{"text": "...", "content": "..."}`, which works as-is with
  [ntfy](https://ntfy.sh), Slack incoming webhooks and Discord webhooks. **Keep the URL out of the
  config file:** a webhook URL is a password. Store it in an environment variable and put the
  variable's *name* in `webhook_url_env`:

  ```bash
  setx AIGOV_WEBHOOK "https://ntfy.sh/your-secret-topic"
  ```

  Then restart the governor (environment variables are read at start). `aigov check` warns if
  the variable is missing.
- **Command:** anything else (Telegram, a desktop toast, a log). It runs with the message as its
  last argument, e.g. `["python", "C:\\scripts\\telegram_send.py"]`, where your script reads its
  bot token from its own environment variable.

**Hooks:** `"hooks": {"on_state_change": [...]}` runs a command on every state change with
`AIGOV_STATE`, `AIGOV_PREVIOUS` and `AIGOV_REASON` set, for pausing a job queue, dimming
lights, or anything else.

## For agents and scripts

- `aigov status` prints JSON: `state`, `reason`, `triggers`, `override`, `gpu_blocked`, and
  `STALE` when the service isn't running.
- The panel's `GET /api/status` adds `explain` (`why`, `next`, `next_at` as a Unix time or null).
- Before loading anything on the GPU, check for `%LOCALAPPDATA%\ai-governor\gpu_blocked.json`.
- `events.jsonl` in the same folder is the full decision log, one JSON object per line.

## Limits

- **Windows only.** It reads Windows' own GPU counters (any GPU vendor) and the Windows session
  list. Linux and macOS support would be very welcome.
- `vram_total_gb` is detected automatically on NVIDIA; on AMD or Intel, set it in the config.
- The primary and `process` workloads are killed, not shut down gracefully. That's deliberate:
  a game should get its memory at once.

## Help make it better

Ideas, bug reports and pull requests are all welcome. Good places to start:

- **Linux / macOS:** per-process GPU memory (`nvidia-smi`, `amdgpu`, Metal) and session detection.
- **More workloads:** vLLM, text-generation-webui, KoboldCpp, Stable Diffusion WebUI.
- **A tray icon** with the state and the overrides.
- **A model-swap button:** stop the primary, load another model in LM Studio, swap back after.
- **Smarter quiet times:** learn how long you usually play.

Open an issue to discuss, or send a PR. See [CONTRIBUTING.md](CONTRIBUTING.md). If you run it on
your own PC, an issue saying which GPU, games and tools you have helps too.

## Develop

```bash
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

To work on the panel without a GPU, a game or a second person, serve it with sample data:

```bash
python scripts/demo_panel.py --scenario game     # also: active, priority, mine
```

## License

MIT. See [LICENSE](LICENSE).
