"""Serve the real panel page with made-up data: for screenshots, and for working on the panel without a GPU.

    python scripts/demo_panel.py [--scenario active|game|priority|mine] [--port 8098]

Buttons answer OK but change nothing. No governor, GPU or game is needed.
"""

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "aigovernor", "panel.html")
NOW = time.time()


def _log(rows):
    out = []
    for i, (event, st, reason) in enumerate(rows):
        ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(NOW - i * 340 - 60))
        out.append({"time": ts, "event": event, "state": st, "reason": reason})
    return out


BASE = {
    "label": "Qwen3 14B",
    "override": {"mode": "auto"},
    "vram_total": 16.0,
    "ram_free": 17.4,
    "commit": 46,
    "priority": {"users": ["Alex"], "present": [], "away_minutes": 120},
    "rules": {
        "other_gpu_gb": 4.0,
        "resume_quiet_minutes": 10,
        "gpu_resume_quiet_minutes": 5,
        "gpu_ignore_apps": ["dwm.exe", "NVIDIA Overlay.exe"],
        "render_apps": [
            "blender.exe",
            "resolve.exe",
            "Adobe Premiere Pro.exe",
            "obs64.exe",
            "HandBrake.exe",
            "UnrealEditor.exe",
        ],
        "game_folders": [
            "Baldur's Gate 3",
            "Cyberpunk 2077",
            "Elden Ring",
            "Hades II",
            "Rocket League",
            "Stardew Valley",
        ],
    },
}

WORKLOADS = lambda primary_on, comfy_on=True, lms_on=False: [
    {
        "name": "Qwen3 14B",
        "type": "process",
        "role": "primary",
        "running": primary_on,
        "stop_on": ["any trigger"],
    },
    {
        "name": "LM Studio",
        "type": "lmstudio",
        "role": "secondary",
        "running": lms_on,
        "stop_on": ["priority_user"],
    },
    {
        "name": "ComfyUI",
        "type": "comfyui",
        "role": "secondary",
        "running": comfy_on,
        "stop_on": ["game", "priority_user"],
    },
]

SCENARIOS = {
    "active": {
        "state": "ACTIVE",
        "reason": "automatic",
        "since": NOW - 47 * 60,
        "triggers": [],
        "workloads": WORKLOADS(True),
        "vram_used": 13.6,
        "gpu": [
            {
                "pid": 18244,
                "name": "llama-server.exe",
                "gb": 11.84,
                "role": "primary",
                "managed": False,
            },
            {"pid": 9120, "name": "python.exe", "gb": 1.12, "role": "below", "managed": True},
            {"pid": 1312, "name": "dwm.exe", "gb": 0.41, "role": "ignored", "managed": False},
            {"pid": 6680, "name": "firefox.exe", "gb": 0.23, "role": "below", "managed": False},
        ],
        "log": _log(
            [
                ("state change", "ACTIVE", "automatic"),
                ("state change", "YIELDED", "back in 5 min (GPU was in use)"),
                ("state change", "YIELDED", "GPU in use: GPU app ComfyUI.exe"),
                ("GPU app found", "", "GPU app python.exe (7.9 GB)"),
                ("state change", "ACTIVE", "automatic"),
                ("governor start", "", "6 game folders, primary: Qwen3 14B, 2 other workloads"),
            ]
        ),
    },
    "game": {
        "state": "YIELDED",
        "reason": "GPU in use: Cyberpunk 2077 (Cyberpunk2077.exe)",
        "since": NOW - 23 * 60,
        "triggers": ["Cyberpunk 2077 (Cyberpunk2077.exe)"],
        "workloads": WORKLOADS(False, comfy_on=False),
        "vram_used": 10.9,
        "gpu": [
            {
                "pid": 22508,
                "name": "Cyberpunk2077.exe",
                "gb": 9.87,
                "role": "trigger",
                "managed": False,
            },
            {"pid": 1312, "name": "dwm.exe", "gb": 0.52, "role": "ignored", "managed": False},
            {"pid": 4410, "name": "Discord.exe", "gb": 0.31, "role": "below", "managed": False},
        ],
        "log": _log(
            [
                ("stopped", "", "ComfyUI :8188 (interrupted, queue cleared, models freed) (game)"),
                (
                    "model stopped",
                    "YIELDED",
                    (
                        "GPU in use: Cyberpunk 2077 (Cyberpunk2077.exe) "
                        "(took 0.08 s, 0.4 s after the game started)"
                    ),
                ),
                ("state change", "YIELDED", "GPU in use: Cyberpunk 2077 (Cyberpunk2077.exe)"),
                ("state change", "ACTIVE", "automatic"),
                ("started", "ACTIVE", "Qwen3 14B after 6.2 s"),
            ]
        ),
    },
    "priority": {
        "state": "YIELDED",
        "reason": "Alex is using this PC (local GPU off for this account)",
        "since": NOW - 8 * 60,
        "triggers": [],
        "workloads": WORKLOADS(False, comfy_on=False, lms_on=False),
        "priority": {"users": ["Alex"], "present": ["Alex"], "away_minutes": 120},
        "vram_used": 6.2,
        "gpu": [
            {
                "pid": 30112,
                "name": "Photoshop.exe",
                "gb": 5.71,
                "role": "trigger",
                "managed": False,
            },
            {"pid": 1312, "name": "dwm.exe", "gb": 0.38, "role": "ignored", "managed": False},
        ],
        "log": _log(
            [
                ("stopped", "", "LM Studio model qwen2.5-coder-7b (priority_user)"),
                (
                    "model stopped",
                    "YIELDED",
                    "Alex is using this PC (local GPU off for this account)",
                ),
                (
                    "state change",
                    "YIELDED",
                    "Alex is using this PC (local GPU off for this account)",
                ),
                ("priority user", "", "Alex present: local GPU off for this account"),
                ("state change", "ACTIVE", "automatic"),
            ]
        ),
    },
    "mine": {
        "state": "PAUSED",
        "reason": "GPU given to you until you give it back",
        "since": NOW - 3 * 60,
        "triggers": [],
        "override": {"mode": "gpu_mine", "until": None, "set_at": NOW - 180, "by": "panel"},
        "workloads": WORKLOADS(False, comfy_on=True),
        "priority": {"users": ["Alex"], "present": ["Alex"], "away_minutes": 120},
        "vram_used": 8.4,
        "gpu": [
            {"pid": 9120, "name": "python.exe", "gb": 7.62, "role": "trigger", "managed": True},
            {"pid": 1312, "name": "dwm.exe", "gb": 0.4, "role": "ignored", "managed": False},
        ],
        "log": _log(
            [
                ("state change", "PAUSED", "GPU given to you until you give it back"),
                ("gpu to me", "PAUSED", "priority block lifted (Alex present)"),
                ("gpu_mine", "", "until you set auto (panel)"),
                (
                    "state change",
                    "YIELDED",
                    "Alex is using this PC (local GPU off for this account)",
                ),
            ]
        ),
    },
}


EXPLAIN = {
    "active": {
        "why": "Override is Auto and nothing else needs the GPU.",
        "next": "none: Qwen3 14B stays on until a game, a GPU program or a person with priority needs the GPU",
        "next_at": None,
    },
    "game": {
        "why": "Override is Auto, but Cyberpunk 2077 (Cyberpunk2077.exe) is running; games always win.",
        "next": "Qwen3 14B starts 10 min after the game closes",
        "next_at": None,
    },
    "priority": {
        "why": "Override is Auto, but Alex is using the PC; that beats every override except GPU to me.",
        "next": "Qwen3 14B can start after Alex signs out, or 120 min after they switch away",
        "next_at": None,
    },
    "mine": {
        "why": "Override is GPU to me: Qwen3 14B stays off and the priority block is lifted.",
        "next": "Qwen3 14B comes back after Give GPU back or Auto",
        "next_at": None,
    },
}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--scenario", choices=sorted(SCENARIOS), default="active")
    ap.add_argument("--port", type=int, default=8098)
    a = ap.parse_args()
    data = {
        **BASE,
        **SCENARIOS[a.scenario],
        "now": NOW,
        "explain": EXPLAIN[a.scenario],
        "job": {"running": False, "steps": []},
    }

    class H(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, body, ctype="application/json"):
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/api/status":
                return self._send({**data, "now": time.time()})
            with open(PAGE, "rb") as f:
                self._send(f.read(), "text/html")

        def do_POST(self):
            self._send({"ok": True, "demo": True})

    print(f"demo panel ({a.scenario}) at http://127.0.0.1:{a.port}/")
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
