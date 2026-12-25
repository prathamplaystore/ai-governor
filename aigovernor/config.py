"""Settings: defaults, loading, and the one-key saves the panel makes."""

import datetime
import json
import os
import shutil

from . import state

DEFAULTS = {
    "poll_seconds": 0.5,
    "panel_port": 8099,
    "heartbeat_stale_seconds": 30,
    "vram_total_gb": 16.0,
    "max_commit_pct": 90.0,
    "start_backoff_seconds": 60,
    "model_load_seconds": 60,  # how long the primary takes to load; only used for the panel countdown
    # games and render apps: the model steps aside the moment one starts
    "game_folders": [],
    "exclude_folders": [],
    "render_apps": [
        "blender.exe",
        "resolve.exe",
        "Adobe Premiere Pro.exe",
        "AfterFX.exe",
        "Photoshop.exe",
        "obs64.exe",
        "HandBrake.exe",
        "UnrealEditor.exe",
        "Unity.exe",
        "houdini.exe",
        "CINEMA 4D.exe",
        "maya.exe",
        "3dsmax.exe",
    ],
    "resume_quiet_minutes": 10,
    # other GPU programs: anything else holding this much GPU memory
    "other_gpu_gb": 4.0,
    "gpu_release_gb": 2.5,
    "gpu_confirm_polls": 2,
    "gpu_hold_seconds": 120,
    "gpu_resume_quiet_minutes": 5,
    "gpu_poll_seconds": 3,
    "gpu_ignore_apps": ["dwm.exe", "NVIDIA Overlay.exe"],
    # other people: while one of these Windows accounts is at the PC, this account uses no local GPU
    "priority_users": [],
    "priority_away_minutes": 120,
    "priority_enforce_seconds": 30,
    "priority_report_gb": 1.0,
    # what the governor controls; see config.example.json
    "workloads": [],
    "notify": {"webhook_url": "", "webhook_url_env": "", "command": []},
    "hooks": {"on_state_change": []},
}


def config_path():
    return os.environ.get("AIGOV_CONFIG") or state.path("config.json")


def load(p=None):
    cfg = json.loads(json.dumps(DEFAULTS))  # deep copy
    try:
        with open(p or config_path(), encoding="utf-8") as f:
            user = json.load(f)
    except OSError:
        user = {}
    for k, v in user.items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    return cfg


def save_key(key, value, p=None):
    """Change one key in the config file, keeping a dated backup from the first change of each day."""
    p = p or config_path()
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    data = {}
    if os.path.exists(p):
        bak = f"{p}.bak-{datetime.date.today():%Y%m%d}"
        if not os.path.exists(bak):
            shutil.copy2(p, bak)
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    data[key] = value
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, p)
