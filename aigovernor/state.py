"""Files the service, CLI, panel and your own agents share. Standard library only.

Everything lives in one folder: %LOCALAPPDATA%\\ai-governor (or $AIGOV_HOME):
  config.json    your settings (see config.example.json)
  state.json     written by the service: {"state": ACTIVE|YIELDED|PAUSED, "reason", "since", "triggers"}
  heartbeat      touched by the service every loop; older than heartbeat_stale_seconds = service not running
  override.json  written by commands: {"mode", "until": epoch or null, "set_at", "by"}
  gpu_blocked.json  present while a priority user has the GPU: agents should load nothing on the GPU
  events.jsonl   the decision log, one JSON object per line
"""

import datetime
import json
import os
import re
import time

MODES = ("auto", "pause", "force_on", "force_all", "gpu_mine")


def home():
    base = os.environ.get("AIGOV_HOME") or os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ai-governor"
    )
    os.makedirs(base, exist_ok=True)
    return base


def path(name):
    return os.path.join(home(), name)


def read_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, p)


def remove(p):
    try:
        os.remove(p)
    except OSError:
        pass


def read_state():
    return read_json(path("state.json"), {})


def read_override(now=None):
    """The current override. A timer that ran out reads as auto, with the old one under "expired"."""
    now = time.time() if now is None else now
    ov = read_json(path("override.json"), {"mode": "auto"})
    if ov.get("mode") != "auto" and ov.get("until") and now >= ov["until"]:
        return {"mode": "auto", "expired": ov}
    return ov


def set_override(mode, minutes=None, by="cli", resume_now=False):
    """Write an override. "GPU to me" (gpu_mine) has no timer and survives a pause: only auto ends it."""
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r} (use one of {', '.join(MODES)})")
    cur = read_override()
    if cur.get("mode") == "gpu_mine" and mode == "pause":
        return cur
    if mode == "gpu_mine":
        minutes = None
    ov = {
        "mode": mode,
        "until": (time.time() + minutes * 60) if minutes else None,
        "set_at": time.time(),
        "by": by,
    }
    if resume_now:
        ov["resume_now"] = True
    write_json(path("override.json"), ov)
    return ov


def touch_heartbeat():
    p = path("heartbeat")
    with open(p, "w"):
        pass
    os.utime(p, None)


def heartbeat_age():
    try:
        return time.time() - os.path.getmtime(path("heartbeat"))
    except OSError:
        return float("inf")


def parse_minutes(text):
    """'2h', '30m', '1h30m', '90' (minutes), '' -> None (no timer). Raises ValueError on anything else."""
    t = (text or "").strip().lower().replace(" ", "")
    if not t:
        return None
    if t.isdigit():
        return int(t)
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m(?:in)?)?", t)
    if not m or not any(m.groups()):
        raise ValueError(f"can't read duration '{text}' (use e.g. 30m, 2h, 1h30m)")
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def fmt_until(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%H:%M") if ts else "you set auto"


def log(event, state="", reason=""):
    """Append one decision to events.jsonl."""
    row = {
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "event": event,
        "state": state,
        "reason": str(reason),
    }
    with open(path("events.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def log_tail(n=20):
    """The last n events, newest first."""
    try:
        with open(path("events.jsonl"), encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out
