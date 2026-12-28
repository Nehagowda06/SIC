"""A pretend air conditioner. It moves the simulated temperature in its room, and nothing else.

options:
  degc_per_min: 1.5     faster than a real one, so a person can watch it work
"""

from __future__ import annotations

from copilot.contracts import ControlConfig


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
