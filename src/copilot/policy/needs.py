"""Which reading calls for which equipment. Shared by the offers (api) and by Auto (edge), so both think alike."""

from __future__ import annotations

from typing import Literal

from copilot.contracts import Profile

Side = Literal["above", "below"]

# Said when equipment has run for a while and the temperature did not follow.
NO_HELP = "It is running, but this room is not changing. A window may be open, or it may need a service."

# kind of switch -> the quantity it helps with, and on which side of what the person likes
SWITCH_HELPS: dict[str, tuple[str, Side]] = {
    "fan": ("air_temperature", "above"),
    "exhaust_fan": ("relative_humidity", "above"),
    "dehumidifier": ("relative_humidity", "above"),
    "humidifier": ("relative_humidity", "below"),
    "fresh_air_fan": ("co2", "above"),
}


def liked(quantity: str, profile: Profile) -> tuple[float, float]:
    """The range a person saved. Only the upper end of CO₂ is theirs to choose."""
    return {"air_temperature": (profile.temp_min_c, profile.temp_max_c),
            "relative_humidity": (profile.rh_min_pct, profile.rh_max_pct),
            "co2": (0.0, profile.co2_max_ppm)}[quantity]


def enough(quantity: str, side: Side, profile: Profile) -> float:
    """Where to stop again. Well inside the range, so nothing switches on and off all the time."""
    low, high = liked(quantity, profile)
    return 0.8 * high if quantity == "co2" else (low + high) / 2
