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
