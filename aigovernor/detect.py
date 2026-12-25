"""What wants the GPU: games and render apps, other GPU programs, and other people at the PC.

Each detector takes its readers as arguments (defaulting to the real Windows ones), so tests can
feed it made-up readings.
"""

import os
import time

import psutil

from . import state, winapi


class GameDetector:
    """Running games (any program started from a game folder) and render apps (by exe name).

    Only new PIDs are inspected, so a poll costs little.
    """

    def __init__(self, cfg, process_iter=psutil.process_iter):
        # (match key, display name): matching ignores case, the name shown keeps it
        self.folders = [
            (os.path.normcase(os.path.normpath(f)) + os.sep, os.path.basename(os.path.normpath(f)))
            for f in cfg["game_folders"]
        ]
        self.exclude = [
            os.path.normcase(os.path.normpath(f)) + os.sep for f in cfg["exclude_folders"]
        ]
        self.renders = {n.lower() for n in cfg["render_apps"]}
        self.process_iter = process_iter
        self.seen, self.triggers, self.kinds, self.started = set(), {}, {}, {}

    def _classify(self, info):
        name = (info.get("name") or "").lower()
        if name in self.renders:
            return "render", name
        exe = info.get("exe")
        if exe:
            e = os.path.normcase(exe)
            if any(e.startswith(x) for x in self.exclude):
                return None
            for f, shown in self.folders:
                if e.startswith(f):
                    return "game", f"{shown} ({os.path.basename(exe)})"
        return None

    def poll(self):
        """Descriptions of the running triggers."""
        live = set()
        for p in self.process_iter(["pid", "name", "exe"]):
            pid = p.info["pid"]
            live.add(pid)
            if pid in self.seen:
                continue
            self.seen.add(pid)
            try:
                hit = self._classify(p.info)
            except psutil.Error:
                hit = None
            if hit:
                self.kinds[pid], self.triggers[pid] = hit
                try:
                    self.started[pid] = p.create_time()
                except psutil.Error:
                    self.started[pid] = time.time()
        self.seen &= live
        for pid in [x for x in self.triggers if x not in live]:
            del self.triggers[pid]
            self.kinds.pop(pid, None)
            self.started.pop(pid, None)
        return sorted(set(self.triggers.values()))

    def running_kinds(self):
        return set(self.kinds.values())

    def first_start(self):
        return min(self.started.values()) if self.started else None


class GpuWatch:
    """Other programs holding a lot of GPU memory: another model in LM Studio or Ollama, ComfyUI, a second server.

    Two-level rule, so tools that hand the GPU back and forth every few seconds count as one episode:
      enter: >= other_gpu_gb on gpu_confirm_polls readings in a row (a one-reading blip is ignored)
      stay:  while the program still holds >= gpu_release_gb
      hold:  after the last one lets go, holding() stays true for gpu_hold_seconds (the next tool's turn)
    """

    def __init__(self, cfg, gpu_memory=winapi.gpu_memory, proc_name=None, clock=time.time):
        self.cfg, self.gpu_memory, self.clock = cfg, gpu_memory, clock
        self.proc_name = proc_name or (lambda pid: psutil.Process(pid).name())
        self.last, self.found, self.pending, self.last_busy = 0.0, {}, {}, 0.0

    def holding(self):
        return bool(
            not self.found
            and self.last_busy
            and self.clock() - self.last_busy < self.cfg.get("gpu_hold_seconds", 0)
        )

    def poll(self, skip_pids=lambda: set(), force=False):
        """{pid: description}. skip_pids returns PIDs never counted (the primary model, games already counted)."""
        if not force and self.clock() - self.last < self.cfg["gpu_poll_seconds"]:
            return self.found
        self.last = self.clock()
        per_pid, _ = self.gpu_memory()
        skip = skip_pids() if per_pid else set()
        # Read on every poll: the panel edits the ignore list live.
        ignore = {n.lower() for n in self.cfg.get("gpu_ignore_apps", [])}
        self.found = {
            p: v for p, v in self.found.items() if v.removeprefix("GPU app ").lower() not in ignore
        }
        need = max(1, int(self.cfg.get("gpu_confirm_polls", 1)))
        release = min(
            self.cfg["other_gpu_gb"],
            float(self.cfg.get("gpu_release_gb", self.cfg["other_gpu_gb"])),
        )
        found, pending = {}, {}
        for pid, gb in (per_pid or {}).items():
            # A reading above the card's size is a broken counter, not real use.
            if gb > self.cfg["vram_total_gb"] or pid in skip:
                continue
            if pid in self.found and gb >= release:
                found[pid] = self.found[pid]
                continue
            if gb < self.cfg["other_gpu_gb"]:
                continue
            try:
                name = self.proc_name(pid)
            except psutil.Error:
                continue
            if name.lower() in ignore:
                continue
            pending[pid] = self.pending.get(pid, 0) + 1
            if pending[pid] >= need:
                found[pid] = f"GPU app {name}"
        self.pending = {p: n for p, n in pending.items() if p not in found}
        if found:
            self.last_busy = self.clock()
        new = set(found) - set(self.found)
        if new:
            state.log(
                "GPU app found",
                "",
                ", ".join(f"{found[p]} ({per_pid[p]:.1f} GB)" for p in sorted(new)),
            )
        self.found = found
        return found


class PriorityUsers:
    """Which of the configured priority accounts count as present.

    At the screen counts. Switched away (fast user switching) counts for priority_away_minutes, so
    a session left open for days does not hold the GPU forever. Falls back to "any session" when
    the session API fails.
    """

    def __init__(self, cfg, sessions=winapi.sessions, clock=time.time):
        self.cfg, self.sessions, self.clock = cfg, sessions, clock
        self.away_since = {}

    def present(self):
        want = {u.lower() for u in self.cfg.get("priority_users", [])}
        if not want:
            return []
        grace = float(self.cfg.get("priority_away_minutes", 120)) * 60
        now = self.clock()
        try:
            found = set()
            for sid, name, st, last in self.sessions():
                if (name or "").lower() not in want:
                    continue
                if st != winapi.WTS_DISCONNECTED:
                    self.away_since.pop(sid, None)
                    found.add(name)
                    continue
                since = last or self.away_since.setdefault(sid, now)
                if now - since < grace:
                    found.add(name)
            return sorted(found)
        except Exception:
            try:
                return sorted({u.name for u in psutil.users() if (u.name or "").lower() in want})
            except Exception:
                return []
