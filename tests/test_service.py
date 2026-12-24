"""Whole poll cycles with fake detectors and workloads: every control, and how they interact."""
import os
import time

import pytest

from aigovernor import notify, service, state, winapi, workloads


class FakeWorkload(workloads.Workload):
    type = "fake"

    def __init__(self, name, role="secondary", stop_on=("game", "render", "priority_user"), pids=()):
        super().__init__({"name": name, "role": role, "stop_on": list(stop_on)})
        self.on, self.stops, self.starts, self._pids = True, 0, 0, set(pids)

    def running(self):
        return self.on

    def pids(self):
        return set(self._pids) if self.on else set()

    def stop(self):
        if not self.on:
            return []
        self.on, self.stops = False, self.stops + 1
        return [self.name]

    def start(self, cfg, on_done=None):
        self.on, self.starts = True, self.starts + 1
        return True


class FakeGames:
    def __init__(self):
        self.triggers, self.kinds = {}, {}

    def poll(self):
        return sorted(set(self.triggers.values()))

    def running_kinds(self):
        return set(self.kinds.values())

    def first_start(self):
        return None


class FakeGpu:
    def __init__(self):
        self.found, self.last_busy, self.hold = {}, 0.0, False

    def poll(self, skip_pids=lambda: set(), force=False):
        return {p: d for p, d in self.found.items() if p not in skip_pids()}

    def holding(self):
        return self.hold


class FakeUsers:
    def __init__(self):
        self.here = []

    def present(self):
        return list(self.here)


@pytest.fixture
def rig(cfg, monkeypatch):
    sent, hooks = [], []
    monkeypatch.setattr(notify, "send", lambda c, text: sent.append(text))
    monkeypatch.setattr(notify, "state_hook", lambda c, new, prev, why: hooks.append((prev, new)))
    monkeypatch.setattr(winapi, "gpu_memory", lambda: ({}, 0.0))
    primary = FakeWorkload("My model", role="primary", pids={500})
    primary.on = False
    server2 = FakeWorkload("second server", stop_on=("game", "render", "priority_user"))
    lms = FakeWorkload("LM Studio", stop_on=("priority_user",), pids={600})
    comfy = FakeWorkload("ComfyUI", stop_on=("gpu_app",), pids={700})
    svc = service.Service(cfg, games=FakeGames(), gpu=FakeGpu(), users=FakeUsers(), primary=primary,
                          secondaries=[server2, lms, comfy])

    class Rig:
        pass
    r = Rig()
    r.svc, r.primary, r.server2, r.lms, r.comfy, r.sent, r.hooks, r.cfg = svc, primary, server2, lms, comfy, sent, hooks, cfg
    r.t = time.time()                    # overrides are timed with the real clock

    def step(dt=1.0):
        r.t += dt
        return svc.step(now=r.t)
    r.step = step
    return r


def game_on(r):
    r.svc.games.triggers[42] = "Cyberpunk 2077 (Cyberpunk2077.exe)"
    r.svc.games.kinds[42] = "game"


def game_off(r):
    r.svc.games.triggers.clear()
    r.svc.games.kinds.clear()


def test_idle_starts_the_primary(rig):
    assert rig.step()[0] == "ACTIVE"
    assert rig.primary.on and rig.primary.starts == 1
    assert state.read_state()["state"] == "ACTIVE"


def test_game_stops_primary_and_the_secondaries_that_stop_on_games(rig):
    rig.step()
    game_on(rig)
    st, why = rig.step()
    assert st == "YIELDED" and "Cyberpunk" in why
    assert not rig.primary.on
    assert not rig.server2.on                     # stop_on includes game
    assert rig.lms.on and rig.comfy.on           # priority_user / gpu_app only
    assert any("stepped aside" in m for m in rig.sent)
    assert ("ACTIVE", "YIELDED") in rig.hooks


def test_back_after_the_quiet_wait_and_give_back_now_skips_it(rig):
    rig.step()
    game_on(rig)
    rig.step()
    game_off(rig)
    assert rig.step()[0] == "YIELDED"            # quiet wait
    rig.step(dt=rig.cfg["resume_quiet_minutes"] * 60 + 1)
    assert rig.svc.state == "ACTIVE" and rig.primary.on
    game_on(rig); rig.step(); game_off(rig); rig.step()
    assert rig.svc.state == "YIELDED"
    state.set_override("auto", resume_now=True)
    assert rig.step()[0] == "ACTIVE"


def test_countdown_updates_do_not_send_messages(rig):
    rig.step()
    game_on(rig); rig.step(); game_off(rig)
    before = len(rig.sent)
    for _ in range(5):
        rig.step(dt=61)
    assert len(rig.sent) == before
    assert "back in" in state.read_state()["reason"]


def test_gpu_program_yields_and_stops_only_gpu_app_secondaries_not_for_their_own_use(rig):
    rig.step()
    rig.svc.gpu.found = {700: "GPU app ComfyUI.exe"}       # ComfyUI's own memory
    assert rig.step()[0] == "YIELDED"
    assert rig.comfy.on                                    # not stopped for holding the GPU itself
    rig.svc.gpu.found = {700: "GPU app ComfyUI.exe", 800: "GPU app ollama.exe"}
    rig.step()
    assert not rig.comfy.on                                # another program holds the GPU
    assert rig.server2.on                                   # server2 does not stop on gpu_app


def test_primary_own_gpu_use_never_counts(rig):
    rig.step()
    rig.svc.gpu.found = {500: "GPU app llama-server.exe"}
    assert rig.step()[0] == "ACTIVE"


def test_priority_user_blocks_everything_and_flags_agents(rig):
    rig.step()
    rig.svc.users.here = ["alice"]
    st, why = rig.step()
    assert st == "YIELDED" and "alice" in why
    assert not rig.primary.on and not rig.server2.on and not rig.lms.on
    assert os.path.exists(state.path("gpu_blocked.json"))
    assert any("alice is using the PC" in m for m in rig.sent)
    rig.svc.users.here = []
    rig.step()
    assert not os.path.exists(state.path("gpu_blocked.json"))
    assert any("has left" in m for m in rig.sent)


def test_priority_beats_force_all_but_not_gpu_mine(rig):
    rig.step()
    state.set_override("force_all", 60)
    rig.svc.users.here = ["alice"]
    assert rig.step()[0] == "YIELDED"
    state.set_override("gpu_mine")
    rig.lms.on = True
    assert rig.step()[0] == "PAUSED"
    assert not os.path.exists(state.path("gpu_blocked.json"))
    rig.step(dt=rig.cfg["priority_enforce_seconds"] + 1)
    assert rig.lms.on                                      # the block is lifted: LM Studio is left alone
    assert not rig.primary.on                              # ...and the primary stays off
    assert any("GPU is yours" in m for m in rig.sent)
    assert state.set_override("pause")["mode"] == "gpu_mine"   # a pause cannot end "GPU to me"
    state.set_override("auto")
    assert rig.step()[0] == "YIELDED"                      # alice is still here
    assert not rig.lms.on


def test_priority_re_enforces_so_a_model_loaded_later_is_cleared(rig):
    rig.svc.users.here = ["alice"]
    rig.step()
    rig.lms.on = True                                      # someone loads a model while alice is here
    rig.step(dt=1)
    assert rig.lms.on                                      # not yet: re-checked every priority_enforce_seconds
    rig.step(dt=rig.cfg["priority_enforce_seconds"])
    assert not rig.lms.on


def test_force_all_keeps_model_on_with_a_game_and_spares_secondaries(rig):
    state.set_override("force_all", 30)
    game_on(rig)
    assert rig.step()[0] == "ACTIVE"
    assert rig.primary.on and rig.server2.on


def test_pause_and_wake_and_timer_expiry(rig):
    rig.step()
    state.set_override("pause", 30)
    assert rig.step()[0] == "PAUSED" and not rig.primary.on
    rig.step(dt=30 * 60 + 1)                               # timer runs out: back to auto
    assert rig.svc.state == "ACTIVE"
    assert state.read_json(state.path("override.json"), {})["by"] == "timer"
    game_on(rig); rig.step(); game_off(rig); rig.step()
    state.set_override("force_on", 60)
    assert rig.step()[0] == "ACTIVE"                       # wake skips the quiet wait
    game_on(rig)
    assert rig.step()[0] == "YIELDED"                      # ...but a game still wins


def test_an_override_that_keeps_the_state_still_updates_the_reason(rig):
    rig.step()
    state.set_override("force_all", 30)
    before = len(rig.sent)
    assert rig.step()[0] == "ACTIVE"
    assert state.read_state()["reason"].startswith("forced on")
    assert len(rig.sent) == before                  # same state: no message


def test_status_reports_stale_without_a_heartbeat(cfg):
    assert service.status(cfg)["state"] == "STALE"
    state.touch_heartbeat()
    state.write_json(state.path("state.json"), {"state": "ACTIVE", "reason": "automatic"})
    assert service.status(cfg)["state"] == "ACTIVE"
