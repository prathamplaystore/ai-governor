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
