import json

import pytest

from aigovernor import cli, config, state, workloads


@pytest.mark.parametrize(
    "text, minutes",
    [("", None), ("90", 90), ("30m", 30), ("2h", 120), ("1h30m", 90), ("45min", 45)],
)
def test_parse_minutes(text, minutes):
    assert state.parse_minutes(text) == minutes


def test_parse_minutes_rejects_junk():
    with pytest.raises(ValueError):
        state.parse_minutes("soon")


def test_override_timer_expires_to_auto():
    state.set_override("pause", 1)
    ov = state.read_override(now=state.read_override()["until"] + 1)
    assert ov["mode"] == "auto" and ov["expired"]["mode"] == "pause"


def test_unknown_mode_is_refused():
    with pytest.raises(ValueError):
        state.set_override("turbo")


def test_config_merges_user_values_over_defaults_and_save_key_backs_up(isolated_home):
    p = config.config_path()
    isolated_home.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"_comment": "x", "other_gpu_gb": 6, "notify": {"webhook_url_env": "MY_HOOK"}}, f)
    c = config.load()
    assert c["other_gpu_gb"] == 6 and c["resume_quiet_minutes"] == 10
    assert c["notify"] == {"webhook_url": "", "webhook_url_env": "MY_HOOK", "command": []}
    assert "_comment" not in c
    config.save_key("priority_users", ["alice"])
    assert config.load()["priority_users"] == ["alice"]
    assert list(isolated_home.glob("config.json.bak-*"))


def test_example_config_is_valid_and_every_workload_builds_when_enabled():
    with open(cli.__file__.replace("cli.py", "config.example.json"), encoding="utf-8") as f:
        example = json.load(f)
    for w in example["workloads"]:
        w["enabled"] = True
    primary, secondaries = workloads.build(example)
    assert primary.name == "My local model"
    assert {w.type for w in secondaries} == {"lmstudio", "ollama", "comfyui", "process"}


@pytest.mark.parametrize(
    "bad, msg",
    [
        ([{"type": "nope"}], "unknown type"),
        ([{"type": "process", "role": "primary", "match": {"exe": "a.exe"}}] * 2, "only one"),
        ([{"type": "lmstudio", "role": "primary"}], "must be a process"),
        ([{"type": "process", "match": {}}], "needs match.exe"),
        ([{"type": "ollama", "stop_on": ["gaming"]}], "unknown stop_on"),
    ],
)
def test_bad_workloads_are_explained(bad, msg):
    with pytest.raises(ValueError, match=msg):
        workloads.build({"workloads": bad})


def test_cli_overrides_write_the_override_file(capsys):
    assert cli.main(["pause", "30m"]) == 0
    assert state.read_override()["mode"] == "pause"
    assert cli.main(["mine"]) == 0
    assert cli.main(["pause"]) == 1  # GPU to me survives a pause
    assert cli.main(["wake"]) == 0  # wake replaces it, default 60 min
    ov = state.read_override()
    assert ov["mode"] == "force_on" and 59 * 60 < ov["until"] - ov["set_at"] <= 60 * 60
    assert cli.main(["give-back", "--now"]) == 0
    assert state.read_override().get("resume_now") is True
    assert cli.main(["pause", "soon"]) == 2


def test_cli_status_prints_json(capsys):
    assert cli.main(["status"]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "STALE"
