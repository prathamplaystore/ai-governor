"""Who gets the GPU. A pure function, so every combination of inputs can be tested.

States:
  ACTIVE   the primary model may run (it is started if it is not)
  YIELDED  something else has the GPU; the model is stopped and comes back on its own
  PAUSED   a person said so; the model is stopped until the timer ends or `auto`

Order, highest first:
  1. a priority user is at the PC           -> YIELDED (beats every override except "GPU to me")
  2. force_all                              -> ACTIVE  (all other rules off)
  3. gpu_mine ("GPU to me now")             -> PAUSED  (priority block lifted, model kept off)
  4. pause                                  -> PAUSED  (wins over triggers: the model is off either way)
  5. a game / render app / GPU program runs -> YIELDED
  6. force_on ("wake")                      -> ACTIVE  (but anything in 5 still wins)
  7. a trigger ended less than the quiet time ago -> YIELDED (resuming soon)
  8. otherwise                              -> ACTIVE
"""

from dataclasses import dataclass, field

from .state import fmt_until


@dataclass
class Inputs:
    mode: str = "auto"
    until: float | None = None
    priority_users: list = field(
        default_factory=list
    )  # present right now (already empty while gpu_mine)
    triggers: list = field(default_factory=list)  # games, render apps, GPU programs (descriptions)
    quiet_left_s: float = 0.0


def decide(i: Inputs) -> tuple[str, str]:
    """Return (state, reason)."""
    if i.priority_users and i.mode != "gpu_mine":
        return (
            "YIELDED",
            f"{', '.join(i.priority_users)} is using this PC (local GPU off for this account)",
        )
    if i.mode == "force_all":
        return "ACTIVE", f"forced on, all rules off until {fmt_until(i.until)}"
    if i.mode == "gpu_mine":
        return "PAUSED", "GPU given to you until you give it back"
    if i.mode == "pause":
        return "PAUSED", f"paused until {fmt_until(i.until)}"
    if i.triggers:
        return "YIELDED", "GPU in use: " + ", ".join(i.triggers)
    if i.mode == "force_on":
        return "ACTIVE", f"forced on until {fmt_until(i.until)}"
    if i.quiet_left_s > 0:
        return "YIELDED", f"back in {max(1, round(i.quiet_left_s / 60))} min (GPU was in use)"
    return "ACTIVE", "automatic"


MODE_LABEL = {
    "auto": "Auto",
    "pause": "Pause",
    "force_on": "{m} on",
    "force_all": "{m} on, ignore all rules",
    "gpu_mine": "GPU to me",
}
TAKING_TURNS = "GPU programs taking turns"


def explain(
    i: Inputs,
    state: str,
    *,
    label="the model",
    games=(),
    gpu_apps=(),
    now=0.0,
    load_s=60,
    game_quiet_min=10,
    gpu_wait_s=480,
    holding_next_at=None,
    loading_until=None,
    away_min=120,
) -> dict:
    """The panel's second status line: why this state under the current override, what happens
    next, and when. Returns {"why", "next", "next_at"}; next_at is a unix time, or None when the
    next step waits on something else (a game closing, a person, a button)."""
    lab = MODE_LABEL.get(i.mode, i.mode).replace("{m}", label)
    back = (
        (f"back to Auto at {fmt_until(i.until)}", i.until)
        if i.until
        else ("none until you change the override", None)
    )

    def out(why, nxt, at=None):
        return {"why": why, "next": nxt, "next_at": at}

    if i.priority_users and i.mode != "gpu_mine":
        who = ", ".join(i.priority_users)
        return out(
            f"Override is {lab}, but {who} is using the PC; that beats every override except GPU to me.",
            f"{label} can start after {who} signs out, or {away_min:.0f} min after they switch away",
        )
    if i.mode == "gpu_mine":
        return out(
            f"Override is GPU to me: {label} stays off and the priority block is lifted.",
            f"{label} comes back after Give GPU back or Auto",
        )
    if i.mode == "pause":
        return out(f"Override is Pause: {label} stays off.", *back)
    if i.mode == "force_all":
        return out(f"Override is {lab}: {label} stays on whatever else runs.", *back)
    if state == "YIELDED":
        if games:
            return out(
                f"Override is {lab}, but {', '.join(games)} is running; games always win.",
                f"{label} starts {game_quiet_min:.0f} min after the game closes",
            )
        apps = [a for a in gpu_apps if a != TAKING_TURNS]
        if apps:
            return out(
                f"Override is {lab}, but {', '.join(apps)} is using a lot of graphics memory.",
                f"{label} starts about {gpu_wait_s / 60:.0f} min after it lets go "
                "(Empty GPU now skips the wait)",
            )
        if holding_next_at:
            return out(
                f"Override is {lab}; a GPU program just let go, so the GPU is held for the next one.",
                f"{label} loads",
                holding_next_at,
            )
        return out(
            f"Override is {lab}; a game or GPU program closed recently, so the rules wait for quiet.",
            f"{label} loads",
            now + i.quiet_left_s + load_s,
        )
    if loading_until and loading_until > now:
        return out(
            f"Override is {lab}; nothing else needs the GPU.", f"{label} is loading", loading_until
        )
    if i.mode == "force_on":
        return out(f"Override is {lab} (games and GPU programs still win).", *back)
    return out(
        "Override is Auto and nothing else needs the GPU.",
        f"none: {label} stays on until a game, a GPU program or a person with priority needs the GPU",
    )
