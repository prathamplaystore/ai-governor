"""Control panel: a local web page served by the service at http://127.0.0.1:<panel_port>/.

Bound to 127.0.0.1 only, so nothing outside this PC can reach it. Write requests need the header
X-Governor: 1 (a page on another site cannot send it without a CORS preflight, which this server
never allows) and a Host of 127.0.0.1 or localhost (blocks DNS rebinding).
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psutil

from . import config, detect, games, state, winapi

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel.html")


class Panel:
    def __init__(self, cfg, svc):
        self.cfg, self.svc = cfg, svc
        self._wl = {"at": 0.0, "data": []}

    def _workloads(self):
        """Workload rows, cached 10 s (asking LM Studio takes about a second)."""
        if time.time() - self._wl["at"] > 10:
            rows = []
            for w in ([self.svc.primary] if self.svc.primary else []) + self.svc.secondaries:
                try:
                    running = w.running()
                except Exception:
                    running = None
                rows.append(
                    {
                        "name": w.name,
                        "type": w.type,
                        "role": w.role,
                        "running": running,
                        "stop_on": sorted(w.stop_on) if w.role != "primary" else ["any trigger"],
                    }
                )
            self._wl = {"at": time.time(), "data": rows}
        return self._wl["data"]

    def status(self):
        cfg, svc = self.cfg, self.svc
        st = state.read_state()
        per_pid, used = winapi.gpu_memory()
        primary = svc._primary_pids()
        managed = set()
        for w in svc.secondaries:
            managed |= svc._own_pids(w)
        ignore = {n.lower() for n in cfg.get("gpu_ignore_apps", [])}
        gpu = []
        for pid, gb in sorted((per_pid or {}).items(), key=lambda x: -x[1]):
            if gb < 0.05:
                continue
            try:
                name = psutil.Process(pid).name()
            except psutil.Error:
                continue
            role = (
                "primary"
                if pid in primary
                else "bad"
                if gb > cfg["vram_total_gb"]
                else "ignored"
                if name.lower() in ignore
                else "trigger"
                if gb >= cfg["other_gpu_gb"]
                else "below"
            )
            gpu.append(
                {
                    "pid": pid,
                    "name": name,
                    "gb": round(gb, 2),
                    "role": role,
                    "managed": pid in managed,
                }
            )
        try:
            avail, commit = winapi.memory()
        except Exception:
            avail = commit = None
        return {
            "now": time.time(),
            "state": st.get("state", "UNKNOWN")
            if state.heartbeat_age() < cfg["heartbeat_stale_seconds"]
            else "STALE",
            "reason": st.get("reason", ""),
            "since": st.get("since"),
            "triggers": st.get("triggers", []),
            "override": state.read_override(),
            "label": svc.label,
            "workloads": self._workloads(),
            "gpu": gpu,
            "vram_used": None if used is None else round(used, 2),
            "vram_total": cfg["vram_total_gb"],
            "ram_free": None if avail is None else round(avail, 1),
            "commit": None if commit is None else round(commit),
            "priority": {
                "users": cfg.get("priority_users", []),
                "present": svc.prio_seen or [],
                "away_minutes": cfg["priority_away_minutes"],
            },
            "rules": {
                "other_gpu_gb": cfg["other_gpu_gb"],
                "resume_quiet_minutes": cfg["resume_quiet_minutes"],
                "gpu_resume_quiet_minutes": cfg["gpu_resume_quiet_minutes"],
                "gpu_ignore_apps": cfg.get("gpu_ignore_apps", []),
                "render_apps": cfg["render_apps"],
                "game_folders": [os.path.basename(f.rstrip("\\/")) for f in cfg["game_folders"]],
            },
            "log": state.log_tail(),
        }

    def set_mode(self, mode, minutes=None, resume_now=False):
        minutes = int(minutes) if minutes else None
        ov = state.set_override(mode, minutes, by="panel", resume_now=resume_now)
        state.log(ov["mode"], "", f"until {state.fmt_until(ov.get('until'))} (panel)")
        return ov

    def _edit_list(self, key, name, on):
        names = [n for n in self.cfg.get(key, []) if n.lower() != name.lower()]
        if on:
            names.append(name)
        self.cfg[key] = names  # live: the detectors read the list on every poll
        config.save_key(key, names)
        state.log(f"{key} changed", "", f"{'added' if on else 'removed'} {name} (panel)")
        return names

    def ignore(self, name, on):
        return self._edit_list("gpu_ignore_apps", name, on)

    def priority(self, name, on):
        return self._edit_list("priority_users", name, on)

    def rescan(self):
        found = games.scan()
        excluded = {os.path.normcase(f) for f in self.cfg["exclude_folders"]}
        folders = sorted(
            {f for f in found if os.path.normcase(f) not in excluded}
            | {f for f in self.cfg["game_folders"] if os.path.isdir(f)},
            key=str.lower,
        )
        self.cfg["game_folders"] = folders
        config.save_key("game_folders", folders)
        self.svc.games = detect.GameDetector(self.cfg)
        state.log("games rescanned", "", f"{len(folders)} game folders (panel)")
        return {"game_folders": len(folders)}


def start(cfg, svc):
    """Serve the panel in a daemon thread. Returns the Panel, or None when the port is taken."""
    panel, port = Panel(cfg, svc), int(cfg.get("panel_port", 8099))
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self):
            if self.headers.get("Host") in allowed:
                return True
            self._send(403, {"error": "bad host"})
            return False

        def do_GET(self):
            if not self._host_ok():
                return
            if self.path in ("/", "/index.html"):
                with open(PAGE, "rb") as f:
                    return self._send(200, f.read(), "text/html")
            if self.path == "/api/status":
                return self._send(200, panel.status())
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._host_ok():
                return
            if self.headers.get("X-Governor") != "1":
                return self._send(403, {"error": "missing X-Governor header"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n < 10000 else {}
                if self.path == "/api/mode":
                    return self._send(
                        200,
                        panel.set_mode(
                            body.get("mode"), body.get("minutes"), bool(body.get("resume_now"))
                        ),
                    )
                if self.path == "/api/ignore":
                    return self._send(
                        200,
                        {
                            "gpu_ignore_apps": panel.ignore(
                                str(body["name"])[:100], bool(body.get("on"))
                            )
                        },
                    )
                if self.path == "/api/priority":
                    name = str(body["name"]).strip()[:64]
                    if not name:
                        raise ValueError("empty account name")
                    return self._send(
                        200, {"priority_users": panel.priority(name, bool(body.get("on")))}
                    )
                if self.path == "/api/rescan":
                    return self._send(200, panel.rescan())
                self._send(404, {"error": "not found"})
            except (ValueError, KeyError, TypeError) as ex:
                self._send(400, {"error": str(ex)})

    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    except OSError as ex:
        state.log("panel not started", "", f"port {port}: {ex}")
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state.log("panel started", "", f"http://127.0.0.1:{port}/")
    return panel
