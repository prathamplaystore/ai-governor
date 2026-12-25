"""The governor service: read the triggers, decide, act. One `step()` per poll.

Run it with `aigov run` (start it at login; see the README). Only one instance runs at a time.
"""

import os
import time

import psutil

from . import config, decide, detect, notify, state, winapi, workloads


class Service:
    def __init__(self, cfg, games=None, gpu=None, users=None, primary=None, secondaries=None):
        self.cfg = cfg
        built_primary, built_secondaries = workloads.build(cfg)
        self.primary = primary if primary is not None else built_primary
        self.secondaries = secondaries if secondaries is not None else built_secondaries
        self.games = games or detect.GameDetector(cfg)
        self.gpu = gpu or detect.GpuWatch(cfg)
        self.users = users or detect.PriorityUsers(cfg)
        self.state, self.reason_key, self.why, self.since = None, "", "", 0.0
        self._login_pending = False
        self.last_game = self.last_trigger = 0.0
        self.seen_set_at = state.read_override().get("set_at")
        self.prio_seen = None  # None until the first poll
        self.mine_announced = False
        self.enforced = {}  # workload name -> (time, trigger kinds) of the last enforcement
        self.reported = set()  # GPU PIDs already reported while a priority user is present
        self.label = self.primary.name if self.primary else "Local AI"
        self.started_at = 0.0  # when the primary was last started (panel countdown)
        self.explain = {}  # why / next / next_at for the panel (decide.explain)

    # ---- helpers --------------------------------------------------------------------------------------------------

    def _notify(self, text):
        notify.send(self.cfg, text)

    def _primary_pids(self):
        return self.primary.pids() if self.primary else set()

    def _own_pids(self, w):
        try:
            return w.own_pids()
        except Exception:
            return set()

    # ---- priority users -------------------------------------------------------------------------------------------

    def _priority(self, present, mode, until):
        """Track logins and the flag file. Returns the users that block this account right now."""
        if mode == "gpu_mine":
            if not self.mine_announced:
                self.mine_announced = True
                state.log(
                    "gpu to me",
                    "PAUSED",
                    "priority block lifted"
                    + (f" ({', '.join(present)} present)" if present else ""),
                )
                self._notify(
                    f"{time.strftime('%H:%M')}: the GPU is yours until you give it back"
                    + (f", although {', '.join(present)} is counted as present" if present else "")
                    + f". {self.label} stays off."
                )
            state.remove(state.path("gpu_blocked.json"))
            self.prio_seen = []
            return []
        if self.mine_announced:
            self.mine_announced = False
            state.log("gpu to me ended", "", "")
            self.prio_seen = []  # re-detect: a present user gets the normal login handling
        first = self.prio_seen is None
        if present != (self.prio_seen or []) or first:
            if present:
                state.write_json(
                    state.path("gpu_blocked.json"),
                    {
                        "blocked": True,
                        "users": present,
                        "since": time.time(),
                        "note": "Another account has the GPU: load nothing on the local GPU from this account.",
                    },
                )
                state.log(
                    "priority user",
                    "",
                    f"{', '.join(present)} present: local GPU off for this account",
                )
                self.enforced = {k: (0.0, v[1]) for k, v in self.enforced.items()}
            else:
                state.remove(state.path("gpu_blocked.json"))
                if not first and self.prio_seen:
                    state.log("priority user", "", "gone: local GPU allowed again")
                    self._notify(
                        f"{time.strftime('%H:%M')}: the other account has left. Local GPU use from this "
                        f"account is allowed again; {self.label} returns after the usual wait."
                    )
                self.reported = set()
        login = bool(present) and present != (self.prio_seen or [])
        self.prio_seen = present
        self._login_pending = login
        return present

    def _report_others(self, present):
        """GPU programs of this account the governor does not manage, reported once each (never killed)."""
        per_pid, _ = winapi.gpu_memory()
        skip = self._primary_pids()
        for w in self.secondaries:
            skip |= self._own_pids(w)
        found = {}
        for pid, gb in (per_pid or {}).items():
            if gb < self.cfg["priority_report_gb"] or pid in skip or pid in self.reported:
                continue
            try:
                p = psutil.Process(pid)
                if workloads.mine(p):
                    found[pid] = f"{p.name()} pid {pid} ({gb:.1f} GB)"
            except psutil.Error:
                pass
        self.reported |= set(found)
        return ", ".join(found[p] for p in sorted(found))

    # ---- secondaries ----------------------------------------------------------------------------------------------

    def _enforce_secondaries(self, kinds, gpu_found, now):
        """Stop each secondary whose stop_on triggers are present. A new trigger kind acts at once; otherwise
        re-enforce every priority_enforce_seconds, so a model loaded later is cleared too."""
        stopped = []
        for w in self.secondaries:
            k = set(kinds)
            if "gpu_app" in k and not set(gpu_found) - self._own_pids(w):
                k.discard("gpu_app")  # only its own processes hold the GPU
            hit = w.stop_on & k
            last_t, last_k = self.enforced.get(w.name, (0.0, set()))
            if not hit:
                self.enforced.pop(w.name, None)
                continue
            if not (hit - last_k) and now - last_t < self.cfg["priority_enforce_seconds"]:
                continue
            self.enforced[w.name] = (now, hit)
            try:
                done = w.stop()
            except Exception as ex:
                state.log("stop failed", "", f"{w.name}: {str(ex)[:150]}")
                done = []
            if done:
                state.log("stopped", "", f"{', '.join(done)} ({', '.join(sorted(hit))})")
                stopped += done
        return stopped

    # ---- one poll -------------------------------------------------------------------------------------------------

    def step(self, now=None):
        now = time.time() if now is None else now
        cfg = self.cfg
        ov = state.read_override(now)
        if ov.get("expired"):
            state.write_json(
                state.path("override.json"), {"mode": "auto", "set_at": now, "by": "timer"}
            )
            state.log("override timer ended", "", ov["expired"].get("mode"))
        if ov.get("set_at") != self.seen_set_at:
            self.seen_set_at = ov.get("set_at")
            if ov.get("resume_now"):  # "give back now": skip the quiet wait
                self.last_trigger = self.last_game = 0.0
                self.gpu.last_busy = 0.0
        mode, until = ov.get("mode", "auto"), ov.get("until")

        prio = self._priority(self.users.present(), mode, until)
        games = self.games.poll()
        gpu_found = self.gpu.poll(lambda: self._primary_pids() | set(self.games.triggers))
        gpu_apps = sorted(set(gpu_found.values()))
        if not gpu_apps and self.gpu.holding():
            gpu_apps = [decide.TAKING_TURNS]
        triggers = sorted(set(games) | set(gpu_apps))
        if games:
            self.last_game = now
        if triggers or prio:
            self.last_trigger = now
        if not self.last_trigger:
            self.last_game = 0.0
        quiet_left = max(
            cfg["resume_quiet_minutes"] * 60 - (now - self.last_game) if self.last_game else 0,
            cfg["gpu_resume_quiet_minutes"] * 60 - (now - self.last_trigger)
            if self.last_trigger
            else 0,
        )

        inputs = decide.Inputs(
            mode=mode,
            until=until,
            priority_users=prio,
            triggers=triggers,
            quiet_left_s=quiet_left,
        )
        new, why = decide.decide(inputs)

        # the primary
        if self.primary:
            if new != "ACTIVE" and self.primary.running():
                t0 = time.time()
                self.primary.stop()
                launched = self.games.first_start() if games else None
                since = (
                    f", {time.time() - launched:.1f} s after the game started" if launched else ""
                )
                state.log("model stopped", new, f"{why} (took {time.time() - t0:.2f} s{since})")
            elif new == "ACTIVE" and not self.primary.running():
                self.primary.start(cfg, on_done=self._notify)
                self.started_at = now

        load_s = cfg["model_load_seconds"]
        hold_s = cfg["gpu_hold_seconds"] + cfg["gpu_resume_quiet_minutes"] * 60 + load_s
        self.explain = decide.explain(
            inputs,
            new,
            label=self.label,
            games=sorted(set(games)),
            gpu_apps=gpu_apps,
            now=now,
            load_s=load_s,
            game_quiet_min=cfg["resume_quiet_minutes"],
            gpu_wait_s=hold_s,
            holding_next_at=(getattr(self.gpu, "last_busy", 0.0) or now) + hold_s
            if gpu_apps == [decide.TAKING_TURNS]
            else None,
            loading_until=self.started_at + load_s if self.started_at else None,
            away_min=cfg["priority_away_minutes"],
        )

        # the secondaries
        kinds = set(self.games.running_kinds())
        if gpu_apps:
            kinds.add("gpu_app")
        if mode == "force_all":
            kinds.clear()
        if prio:
            kinds.add("priority_user")
        stopped = self._enforce_secondaries(kinds, gpu_found, now)
        if prio:
            others = self._report_others(prio)
            if others:
                state.log("priority user", "", "still on the GPU (not stopped): " + others)
            if self._login_pending:
                self._notify(
                    f"{time.strftime('%H:%M')}: {', '.join(prio)} is using the PC. Local GPU use from this "
                    f"account is off. Stopped: {', '.join(stopped) or 'nothing was running'}."
                    + (f" Still holding GPU memory (not stopped): {others}." if others else "")
                )
            elif stopped or others:
                self._notify(
                    f"{time.strftime('%H:%M')}: while the other account is here, the governor stopped: "
                    f"{', '.join(stopped) or 'nothing'}."
                    + (f" Still on the GPU: {others}." if others else "")
                )
        elif stopped:
            self._notify(
                f"Stopped {', '.join(stopped)} because {', '.join(triggers) or 'the GPU is in use'}. "
                "Start it again yourself when you need it."
            )

        # state, log, notifications
        key = (
            (", ".join(sorted(set(games))) or "gpu")
            if (triggers or prio) and new == "YIELDED"
            else (why if new != "YIELDED" else "quiet")
        )
        if new != self.state or (new == "YIELDED" and key != self.reason_key):
            if new != self.state:
                self.since = now
            state.write_json(
                state.path("state.json"),
                {"state": new, "reason": why, "since": self.since, "triggers": triggers},
            )
            if self.state is not None:
                state.log("state change", new, why)
                if new != self.state:
                    msg = {
                        "YIELDED": f"{self.label} stepped aside: {why}.",
                        "PAUSED": f"{self.label} paused ({why}).",
                        "ACTIVE": f"{self.label} is back."
                        if self.state in ("YIELDED", "PAUSED")
                        else "",
                    }[new]
                    if msg:
                        self._notify(msg)
                    notify.state_hook(cfg, new, self.state, why)
            self.state, self.reason_key = new, key
        elif why != self.why:
            # same state, new detail (a countdown, another end time): update the file, no message
            state.write_json(
                state.path("state.json"),
                {"state": new, "reason": why, "since": self.since, "triggers": triggers},
            )
            self.reason_key = key
        self.why = why
        return new, why


def run(cfg_path=None):
    cfg = config.load(cfg_path)
    pidfile = state.path("governor.pid")
    if os.path.exists(pidfile):
        try:
            with open(pidfile) as f:
                old = int(f.read().strip())
            if (
                old != os.getpid()
                and psutil.pid_exists(old)
                and "aigov" in " ".join(psutil.Process(old).cmdline()).lower()
            ):
                print(f"ai-governor is already running (pid {old})")
                return 1
        except (ValueError, psutil.Error, OSError):
            pass
    with open(pidfile, "w") as f:
        f.write(str(os.getpid()))
    svc = Service(cfg)
    state.log(
        "governor start",
        "",
        f"pid {os.getpid()}, {len(cfg['game_folders'])} game folders, "
        f"primary: {svc.primary.name if svc.primary else 'none'}, {len(svc.secondaries)} other workloads",
    )
    from . import panel

    panel.start(cfg, svc)
    try:
        while True:
            state.touch_heartbeat()
            svc.step()
            time.sleep(cfg["poll_seconds"])
    finally:
        state.log("governor stop", svc.state or "", "")
        state.remove(pidfile)


def status(cfg=None):
    """Machine-readable status for scripts and agents."""
    cfg = cfg or config.load()
    st, ov, age = state.read_state(), state.read_override(), state.heartbeat_age()
    detail = st.get("state", "UNKNOWN") if age < cfg["heartbeat_stale_seconds"] else "STALE"
    return {
        "state": detail,
        "reason": st.get("reason", "") if detail != "STALE" else "the service is not running",
        "since": st.get("since"),
        "triggers": st.get("triggers", []),
        "override": ov,
        "gpu_blocked": state.read_json(state.path("gpu_blocked.json"), None),
        "heartbeat_age_s": None if age == float("inf") else round(age, 1),
    }
