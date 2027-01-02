"""Auto: keeps each room in the range the tenant saved, without asking each time.

The tenant switches it on, in the settings of their own screen. That is a standing yes, for their own range and for
nothing else (DESIGN.md, rule 12). It is plain arithmetic: no language model has a say. Our own network does. When it is
not sure about a reading, Auto goes by the network's best guess and watches: if the room does not follow, it stops.
When the reading is probably wrong, Auto acts only if the whole likely range is on the wrong side.

What somebody sets by hand counts more, for two hours in that room (`Store.by_hand`).
"""

from __future__ import annotations

from dataclasses import dataclass

from copilot.contracts import ControlConfig, Profile, SwitchConfig
from copilot.policy.needs import SWITCH_HELPS, enough, liked

DOUBT = "Auto waits: I am not sure enough about the reading here."
STOPPED = "Auto stopped: the room did not follow, and the sensor may be wrong."
TOO_HOT_FOR_FAN = "Auto keeps the fan off: in heat like this it does not cool people."
NOTHING = "Auto waits: there is no good reading here."
WORDS = {("air_temperature", "above"): "warmer", ("air_temperature", "below"): "colder", ("relative_humidity", "above"): "more humid",
         ("relative_humidity", "below"): "drier", ("co2", "above"): "higher in CO₂"}


@dataclass(frozen=True)
class Reading:
    """What is known about one quantity in one room now. `value` is None when it may not be used.

    `low` and `high`: where our own network thinks the true value of a doubted reading lies. `guess`: its best guess,
    to start with. `going`: the same once it is running, because a sensor that follows the equipment probably works.
    """

    value: float | None
    doubted: bool = False
    low: float | None = None
    high: float | None = None
    guess: float | None = None
    going: float | None = None

    def against(self, side: str, running: bool = False) -> float | None:
        """The value to judge this side by. In great doubt it is the end of the range that speaks most against acting."""
        best = self.value if self.value is not None else self.going if running else self.guess
        if best is not None:
            return best
        return self.low if side == "above" else self.high


class Auto:
    """Remembers what it started, so that it can stop at the middle of the range and not at its edge."""

    def __init__(self):
        self._running: dict[str, str] = {}       # control or switch -> the side it works against
        self._stopped: set[str] = set()          # it was tried on a doubted reading, and nothing followed

    def forget(self, key: str) -> None:
        self._running.pop(key, None)
        self._stopped.discard(key)

    def _side(self, key: str, quantity: str, sides: list[str], reading: Reading, profile: Profile) -> tuple[str | None, str | None]:
        """(the side to work against now, why)"""
        if reading.value is None and reading.low is None:            # off for now, but it goes on where it was when the reading comes back
            return None, DOUBT if reading.doubted else NOTHING
        low, high = liked(quantity, profile)
        side = self._running.get(key)
        if side:
            stop = enough(quantity, side, profile)
            if side not in sides or (reading.against(side, True) <= stop if side == "above" else reading.against(side, True) >= stop):
                side = None
        if side is None:
            side = next((s for s in sides if (reading.against(s) > high if s == "above" else reading.against(s) < low)), None)
        if side is None and reading.doubted:                         # it may still go on where it was
            return None, DOUBT
        if side is None:
            self.forget(key)
            return None, None
        self._running[key] = side
        if reading.doubted:
            return side, f"Auto: I am not sure of the exact value, but this room is {WORDS[quantity, side]} than the range you like."
        return side, f"Auto: this room was {WORDS[quantity, side]} than the range you like."

    def temperature(self, c: ControlConfig, reading: Reading, profile: Profile, follows: bool = True) -> tuple[float | None, str | None]:
        """(temperature to aim for, why). None means nothing to do. `follows`: did the room react to the equipment?"""
        if not reading.doubted and reading.value is not None:
            self._stopped.discard(c.control_id)
        elif not follows or c.control_id in self._stopped:
            self._running.pop(c.control_id, None)
            self._stopped.add(c.control_id)
            return None, STOPPED
        sides = [s for s, way in (("above", "cool"), ("below", "heat")) if way in c.can]
        side, why = self._side(c.control_id, "air_temperature", sides, reading, profile)
        if side is None:
            return None, why
        goal = min(c.max_c, max(c.min_c, enough("air_temperature", side, profile)))
        return round(round((goal - c.min_c) / c.step_c) * c.step_c + c.min_c, 2), why

    def switch(self, w: SwitchConfig, reading: Reading, profile: Profile, fan_up_to: float | None = None) -> tuple[bool, str | None]:
        """`fan_up_to`: above this temperature a fan warms people instead of cooling them."""
        quantity, side = SWITCH_HELPS[w.kind]
        best = reading.value if reading.value is not None else reading.high
        if w.kind == "fan" and fan_up_to is not None and best is not None and best > fan_up_to:
            return False, TOO_HOT_FOR_FAN
        now, why = self._side(w.switch_id, quantity, [side], reading, profile)
        return now is not None, why
