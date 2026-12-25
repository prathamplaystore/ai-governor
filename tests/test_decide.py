"""Every rule in the decision order, and how they rank against each other."""

import pytest

from aigovernor.decide import Inputs, decide

GAME = ["Cyberpunk 2077 (Cyberpunk2077.exe)"]
ALICE = ["alice"]


@pytest.mark.parametrize(
    "inputs, expected",
    [
        (Inputs(), "ACTIVE"),
        (Inputs(triggers=GAME), "YIELDED"),
        (Inputs(quiet_left_s=120), "YIELDED"),
        (Inputs(mode="pause"), "PAUSED"),
        (Inputs(mode="force_on"), "ACTIVE"),
        (Inputs(mode="force_all"), "ACTIVE"),
        (Inputs(mode="gpu_mine"), "PAUSED"),
        (Inputs(priority_users=ALICE), "YIELDED"),
    ],
)
def test_single_rules(inputs, expected):
    assert decide(inputs)[0] == expected


def test_priority_user_beats_every_override_but_gpu_mine():
    for mode in ("auto", "pause", "force_on", "force_all"):
        state, why = decide(Inputs(mode=mode, priority_users=ALICE, triggers=GAME))
        assert state == "YIELDED" and "alice" in why
    assert decide(Inputs(mode="gpu_mine", priority_users=ALICE))[0] == "PAUSED"


def test_force_all_beats_games():
    assert decide(Inputs(mode="force_all", triggers=GAME))[0] == "ACTIVE"


def test_pause_wins_over_a_game():
    # the model is off either way; staying PAUSED avoids flapping between PAUSED and YIELDED
    assert decide(Inputs(mode="pause", triggers=GAME))[0] == "PAUSED"


def test_a_game_beats_wake():
    assert decide(Inputs(mode="force_on", triggers=GAME))[0] == "YIELDED"


def test_wake_skips_the_quiet_wait():
    assert decide(Inputs(mode="force_on", quiet_left_s=300))[0] == "ACTIVE"


def test_reasons_name_the_trigger_and_the_countdown():
    assert "Cyberpunk" in decide(Inputs(triggers=GAME))[1]
    assert "back in 5 min" in decide(Inputs(quiet_left_s=299))[1]


# ---- explain: the panel's "why / next / when" line ----------------------------------------------

from aigovernor.decide import TAKING_TURNS, explain


def test_explain_gpu_mine_waits_on_a_button():
    e = explain(Inputs(mode="gpu_mine"), "PAUSED", label="Qwen")
    assert "GPU to me" in e["why"] and "Give GPU back" in e["next"] and e["next_at"] is None


def test_explain_timed_pause_says_when_it_ends():
    e = explain(Inputs(mode="pause", until=2000.0), "PAUSED")
    assert e["next_at"] == 2000.0 and "back to Auto" in e["next"]


def test_explain_priority_user_names_them():
    e = explain(Inputs(priority_users=ALICE), "YIELDED", away_min=90)
    assert "alice" in e["why"] and "90 min" in e["next"]


def test_explain_game_and_gpu_program():
    e = explain(Inputs(triggers=GAME), "YIELDED", games=GAME, game_quiet_min=10)
    assert "games always win" in e["why"] and "10 min" in e["next"]
    e = explain(
        Inputs(triggers=["GPU app x.exe"]), "YIELDED", gpu_apps=["GPU app x.exe"], gpu_wait_s=480
    )
    assert "x.exe" in e["why"] and "8 min" in e["next"] and "Empty GPU" in e["next"]


def test_explain_countdowns():
    e = explain(Inputs(quiet_left_s=120), "YIELDED", now=1000.0, load_s=60)
    assert e["next_at"] == 1180.0
    e = explain(
        Inputs(triggers=[TAKING_TURNS]), "YIELDED", gpu_apps=[TAKING_TURNS], holding_next_at=1500.0
    )
    assert e["next_at"] == 1500.0 and "held" in e["why"]
    e = explain(Inputs(), "ACTIVE", now=1000.0, loading_until=1030.0)
    assert e["next_at"] == 1030.0 and "loading" in e["next"]


def test_explain_auto_and_active_has_no_countdown():
    e = explain(Inputs(), "ACTIVE", now=1000.0, loading_until=900.0)
    assert e["next_at"] is None and "Auto" in e["why"]
