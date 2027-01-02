"""A pretend air conditioner. It moves the simulated temperature in its room, and nothing else.

options:
  degc_per_min: 1.5     faster than a real one, so a person can watch it work
  past_starts: config/recordings/starts-office.csv     a recording of earlier runs, for the page Equipment (api/wear.py)
  note: What the screens say about that recording
"""

from __future__ import annotations

import csv

from copilot.contracts import ControlConfig


def recorded_starts(path: str) -> list[tuple[int, float, float]]:
    """(days ago, temperature at the start, how far the room moved), oldest first."""
    with open(path, encoding="utf-8", newline="") as f:
        return [(int(r["days_ago"]), float(r["start_c"]), float(r["moved_c"])) for r in csv.DictReader(f)]


class Driver:
    simulated = True

    def __init__(self, config: ControlConfig):
        self.config = config
        self._rate = float(config.options.get("degc_per_min", 1.5)) / 60
        self._sensor = None

    def attach(self, sensor) -> None:
        """The simulated sensor to act on. A real sensor has no `push`, so it can never be moved."""
        if not hasattr(sensor, "push"):
            raise ValueError(f"{self.config.control_id}: a simulated control needs a simulated sensor")
        self._sensor = sensor

    def apply(self, doing: str, target_c: float | None) -> None:
        self._sensor.push(self.config.channel_id, {"cool": -self._rate, "heat": self._rate}.get(doing, 0.0))

    def close(self) -> None:
        pass
