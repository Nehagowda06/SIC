"""A pretend fan or dehumidifier. It moves one simulated value, or nothing at all.

options:
  channel_id: bathroom.rh
  per_min: -4           how fast that value moves while it is on
"""

from __future__ import annotations

from copilot.contracts import SwitchConfig


class Driver:
    simulated = True

    def __init__(self, config: SwitchConfig):
        self._id, self._channel = config.switch_id, config.options.get("channel_id")
        self._rate = float(config.options.get("per_min", 0)) / 60
        self._sensor = None

    def attach(self, sensor_of) -> None:
        """`sensor_of` finds the driver behind a channel. A real sensor has no `push`, so it can never be moved."""
        if self._channel is None:
            return
        self._sensor = sensor_of(self._channel)
        if not hasattr(self._sensor, "push"):
            raise ValueError(f"{self._id}: a simulated switch needs a simulated sensor")

    def apply(self, on: bool) -> None:
        if self._sensor is not None:
            self._sensor.push(self._channel, self._rate if on else 0.0)

    def close(self) -> None:
        pass
