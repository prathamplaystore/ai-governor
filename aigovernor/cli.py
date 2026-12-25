"""aigov: command line for the governor.

aigov init                write a starter config (finds your games and GPU size)
aigov check               validate the config and show what the governor sees right now
aigov run                 the service (start it at login)
aigov status              JSON: state, reason, triggers, override

aigov pause [30m|2h]      model off until the timer ends or `auto` (no timer: until auto)
aigov wake [60m]          model on even when idle rules say wait (games and GPU programs still win)
aigov force-all [30m]     model on, every rule off (it may fight a game for GPU memory)
aigov mine                "GPU to me now": lifts the priority-user block, keeps the model off, no timer
aigov auto [--now]        back to the rules; --now skips the quiet wait (alias: give-back)
aigov stop                stop the service

aigov games [--save]      list installed games found from launchers; --save adds them to the config
"""

import argparse
import json
import os
import sys

import psutil

from . import __version__, config, games, service, state, winapi, workloads


def _print(obj):
    print(json.dumps(obj, indent=1, ensure_ascii=False))


def _override(mode, duration=None, resume_now=False):
    minutes = state.parse_minutes(duration) if duration else None
    if mode == "force_on" and minutes is None:
        minutes = 60
    ov = state.set_override(mode, minutes, by="cli", resume_now=resume_now)
    if ov.get("mode") != mode:
        _print(
            {
                "ok": False,
                "mode": ov["mode"],
                "note": "the GPU is given to you; only `aigov auto` ends that",
            }
        )
        return 1
    state.log(mode, "", f"until {state.fmt_until(ov.get('until'))} (cli)")
    _print({"ok": True, "mode": mode, "until": state.fmt_until(ov.get("until"))})
    return 0


def cmd_init(a):
    p = config.config_path()
    if os.path.exists(p) and not a.force:
        print(f"{p} already exists (use --force to replace it)")
        return 1
    with open(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.example.json"),
        encoding="utf-8",
    ) as f:
        cfg = json.load(f)
    cfg["game_folders"] = sorted(games.scan(), key=str.lower)
    cfg["vram_total_gb"] = winapi.vram_total_gb() or cfg["vram_total_gb"]
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    print(
        f"wrote {p}\n  {len(cfg['game_folders'])} game folders found, GPU memory {cfg['vram_total_gb']} GB\n"
        "  workloads are examples and switched off: edit them, then run `aigov check`"
    )
    return 0


def cmd_check(a):
    cfg, ok = config.load(), True
    print(
        f"config: {config.config_path()}"
        + ("" if os.path.exists(config.config_path()) else " (missing: defaults)")
    )
    try:
        primary, secondaries = workloads.build(cfg)
    except ValueError as ex:
        print(f"  ERROR {ex}")
        return 1
    for w in ([primary] if primary else []) + secondaries:
        try:
            running = w.running()
        except Exception as ex:
            running = f"unknown ({ex})"
        extra = "" if w.role == "primary" else f", stops on {', '.join(sorted(w.stop_on))}"
        print(f"  workload {w.name!r}: {w.type}, {w.role}{extra}, running: {running}")
        if w.role == "primary" and not w.start_cmd:
            print("    note: no start command, so the governor only ever stops it")
    if not primary:
        print("  no primary workload: the governor will report state but start and stop no model")
    missing = [f for f in cfg["game_folders"] if not os.path.isdir(f)]
    print(
        f"  {len(cfg['game_folders'])} game folders"
        + (f", {len(missing)} missing: {missing[:3]}" if missing else "")
    )
    per_pid, used = winapi.gpu_memory()
    if per_pid is None:
        print("  WARNING GPU memory counters unreadable: the 'other GPU programs' rule is off")
        ok = False
    else:
        print(
            f"  GPU: {used:.1f} of {cfg['vram_total_gb']} GB used; programs at or over {cfg['other_gpu_gb']} GB now:"
        )
        for pid, gb in sorted(per_pid.items(), key=lambda x: -x[1]):
            if gb >= cfg["other_gpu_gb"]:
                try:
                    name = psutil.Process(pid).name()
                except psutil.Error:
                    name = "?"
                tag = (
                    " (ignored)"
                    if name.lower() in {n.lower() for n in cfg["gpu_ignore_apps"]}
                    else ""
                )
                print(f"    {name} pid {pid}: {gb:.1f} GB{tag}")
    if cfg["priority_users"]:
        try:
            seen = {name: st for _, name, st, _ in winapi.sessions()}
            for u in cfg["priority_users"]:
                st = next((v for k, v in seen.items() if k.lower() == u.lower()), None)
                print(
                    f"  priority user {u!r}: "
                    + (
                        "not logged in"
                        if st is None
                        else "at the PC"
                        if st != winapi.WTS_DISCONNECTED
                        else "switched away"
                    )
                )
        except OSError as ex:
            print(
                f"  WARNING session list unreadable ({ex}): priority users fall back to any login"
            )
    n = cfg["notify"]
    if n.get("webhook_url_env") and not os.environ.get(n["webhook_url_env"]):
        print(
            f"  WARNING notify.webhook_url_env is {n['webhook_url_env']!r} but that variable is not set"
        )
    print("ok" if ok else "ok, with warnings")
    return 0


def cmd_stop(a):
    try:
        with open(state.path("governor.pid")) as f:
            pid = int(f.read().strip())
        psutil.Process(pid).kill()
        _print({"ok": True, "stopped": pid})
    except (OSError, ValueError, psutil.Error) as ex:
        _print({"ok": False, "error": str(ex)})
    return 0


def cmd_games(a):
    found = games.scan()
    for p, src in sorted(found.items(), key=lambda x: (x[1], x[0].lower())):
        print(f"{src:10} {p}")
    print(f"# {len(found)} folders")
    if a.save:
        cfg = config.load()
        folders = sorted(set(cfg["game_folders"]) | set(found), key=str.lower)
        config.save_key("game_folders", folders)
        print(f"saved {len(folders)} game folders to {config.config_path()}")
    return 0


def build_parser():
    p = argparse.ArgumentParser(
        prog="aigov",
        description="GPU governor for local AI on a shared Windows PC.",
        epilog=__doc__.split("\n\n", 1)[1],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="command")
    s = sub.add_parser("init", help="write a starter config")
    s.add_argument("--force", action="store_true", help="replace an existing config")
    s.set_defaults(func=cmd_init)
    sub.add_parser("check", help="validate the config").set_defaults(func=cmd_check)
    sub.add_parser("run", help="run the service").set_defaults(func=lambda a: service.run() or 0)
    sub.add_parser("status", help="print the status as JSON").set_defaults(
        func=lambda a: _print(service.status()) or 0
    )
    for name, mode, hlp in (
        ("pause", "pause", "model off"),
        ("wake", "force_on", "model on (triggers still win)"),
        ("force-all", "force_all", "model on, all rules off"),
    ):
        s = sub.add_parser(name, help=hlp)
        s.add_argument(
            "duration", nargs="?", help="e.g. 30m, 2h, 1h30m (default: no timer; wake: 60m)"
        )
        s.set_defaults(func=lambda a, m=mode: _override(m, a.duration))
    sub.add_parser("mine", help="GPU to me now").set_defaults(func=lambda a: _override("gpu_mine"))
    for name in ("auto", "give-back"):
        s = sub.add_parser(name, help="back to the rules")
        s.add_argument("--now", action="store_true", help="skip the quiet wait")
        s.set_defaults(func=lambda a: _override("auto", resume_now=a.now))
    sub.add_parser("stop", help="stop the service").set_defaults(func=cmd_stop)
    s = sub.add_parser("games", help="list installed games")
    s.add_argument("--save", action="store_true", help="add them to the config")
    s.set_defaults(func=cmd_games)
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        return a.func(a)
    except ValueError as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
