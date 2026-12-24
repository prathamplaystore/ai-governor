"""Detectors fed made-up readings: games, other GPU programs, priority users."""
import os

from aigovernor import detect, winapi


class FakeProc:
    def __init__(self, pid, name, exe):
        self.info = {"pid": pid, "name": name, "exe": exe}

    def create_time(self):
        return 1000.0


def test_game_detector_finds_games_and_render_apps_and_honours_exclusions(cfg, tmp_path):
    games = tmp_path / "Steam" / "common"
    cfg["game_folders"] = [str(games / "Cyberpunk 2077"), str(games / "Tools")]
    cfg["exclude_folders"] = [str(games / "Tools" / "Overlay")]
    procs = [FakeProc(1, "Cyberpunk2077.exe", str(games / "Cyberpunk 2077" / "bin" / "Cyberpunk2077.exe")),
             FakeProc(2, "blender.exe", r"C:\Program Files\Blender\blender.exe"),
             FakeProc(3, "overlay.exe", str(games / "Tools" / "Overlay" / "overlay.exe")),
             FakeProc(4, "notepad.exe", r"C:\Windows\notepad.exe")]
    det = detect.GameDetector(cfg, process_iter=lambda attrs: procs)
    assert det.poll() == ["Cyberpunk 2077 (Cyberpunk2077.exe)", "blender.exe"]
    assert det.running_kinds() == {"game", "render"}
    procs.pop(0)                                    # the game closes
    assert det.poll() == ["blender.exe"]
    assert det.running_kinds() == {"render"}


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def _watch(cfg, readings, clock):
    names = {10: "LM Studio.exe", 11: "ComfyUI.exe", 12: "dwm.exe"}
    return detect.GpuWatch(cfg, gpu_memory=lambda: (readings, sum(readings.values())),
                           proc_name=lambda pid: names[pid], clock=clock)


def test_gpu_program_needs_two_readings_then_stays_until_below_release(cfg):
    clock, readings = Clock(), {10: 6.0}
    w = _watch(cfg, readings, clock)
    assert w.poll(force=True) == {}                 # one reading is a blip
    assert w.poll(force=True) == {10: "GPU app LM Studio.exe"}
    readings[10] = 3.0                              # below other_gpu_gb (4) but above release (2.5): stays
    assert 10 in w.poll(force=True)
    readings[10] = 1.0
    assert w.poll(force=True) == {}


def test_gpu_hold_covers_tools_taking_turns(cfg):
    clock, readings = Clock(), {10: 6.0}
    w = _watch(cfg, readings, clock)
    w.poll(force=True), w.poll(force=True)
    readings.clear()
    w.poll(force=True)
    assert w.holding()                              # LM Studio let go; ComfyUI's turn is probably next
    clock.t += cfg["gpu_hold_seconds"] + 1
    assert not w.holding()


def test_gpu_ignore_list_skip_pids_and_broken_readings(cfg):
    clock = Clock()
    w = _watch(cfg, {10: 6.0, 11: 999.0, 12: 6.0}, clock)
    for _ in range(3):
        found = w.poll(skip_pids=lambda: {10}, force=True)
    assert found == {}                              # 10 skipped, 11 above the card's size, 12 ignored


def test_gpu_counters_unreadable_means_nothing_found(cfg):
    w = detect.GpuWatch(cfg, gpu_memory=lambda: (None, None), proc_name=lambda pid: "x")
    assert w.poll(force=True) == {}


def test_priority_user_present_at_screen_and_within_grace_when_switched_away(cfg):
    cfg["priority_users"] = ["Alice"]
    clock = Clock()
    clock.t = 10_000.0
    rows = [(2, "alice", winapi.WTS_ACTIVE, None), (3, "bob", winapi.WTS_ACTIVE, None)]
    users = detect.PriorityUsers(cfg, sessions=lambda: rows, clock=clock)
    assert users.present() == ["alice"]
    rows[0] = (2, "alice", winapi.WTS_DISCONNECTED, clock.t - 60)      # switched away a minute ago
    assert users.present() == ["alice"]
    rows[0] = (2, "alice", winapi.WTS_DISCONNECTED, clock.t - cfg["priority_away_minutes"] * 60 - 1)
    assert users.present() == []


def test_priority_switched_away_without_a_time_uses_first_seen(cfg):
    cfg["priority_users"] = ["alice"]
    clock = Clock()
    users = detect.PriorityUsers(cfg, sessions=lambda: [(2, "Alice", winapi.WTS_DISCONNECTED, None)], clock=clock)
    assert users.present() == ["Alice"]
    clock.t += cfg["priority_away_minutes"] * 60 + 1
    assert users.present() == []


def test_no_priority_users_configured_never_reads_sessions(cfg):
    def boom():
        raise AssertionError("should not be called")
    assert detect.PriorityUsers(cfg, sessions=boom).present() == []


def test_real_session_api_lists_this_account():
    names = {n.lower() for _, n, _, _ in winapi.sessions()}
    assert (os.environ.get("USERNAME") or "").lower() in names
