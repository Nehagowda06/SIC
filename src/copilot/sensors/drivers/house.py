"""A pretend room in winter, with walls that hold warmth, weather, sun and a price for electricity. For trying plans ahead.

It is the ordinary simulated sensor (sensors/sim.py), but one of its temperatures follows a small physical room instead of a wave.
Everything in it is made up: the weather repeats with small changes, and the prices belong to no supplier.

options:
  signals: {...}                as in sensors/sim.py
  house:
    channel: studio.temp        the temperature that follows the room
    kw: 1.5                     what the heater uses while it runs
    prices: {0: 0.20, 6: 0.30, 17: 0.45, 21: 0.30}      from which hour, for one kWh
"""

from __future__ import annotations

import math
import time
from datetime import datetime

from copilot.contracts import DeviceConfig
from copilot.sensors import sim

MINUTE = 60.0
PAST_DAYS = 21
WARMS = 5.0            # °C an hour while the heater runs


def _hour(ts: float) -> float:
    t = datetime.fromtimestamp(ts)
    return t.hour + t.minute / 60


def outdoor(ts: float) -> float:
    return 4 + 4 * math.sin(2 * math.pi * (_hour(ts) - 9) / 24) + 2 * math.sin(ts / 86400 * 1.3)


def sun(ts: float) -> float:
    return max(0.0, 420 * math.sin(math.pi * (_hour(ts) - 8) / 8)) * (0.7 + 0.3 * math.sin(ts / 86400 * 2.1)) if 8 < _hour(ts) < 16 else 0.0


class Driver(sim.Driver):
    def __init__(self, config: DeviceConfig, now=time.monotonic, sleep=time.sleep, wall=time.time):
        super().__init__(config, now, sleep)
        h = config.options.get("house") or {}
        self.channel = h.get("channel")
        if self.channel not in self._signals:
            raise ValueError(f"{config.device_id}: options.house.channel must be one of its own channels")
        self.kw = float(h.get("kw", 1.5))
        self._prices = sorted((int(k), float(v)) for k, v in (h.get("prices") or {0: 0.3}).items())
        if self._prices[0][0] != 0:
            raise ValueError(f"{config.device_id}: options.house.prices must begin at hour 0")
        self._wall = wall
        self.temp, self.walls, self.at = 20.5, 19.0, 0.0
        self._past = self._grow_up()

    def _price(self, ts: float) -> float:
        return [p for since, p in self._prices if _hour(ts) >= since][-1]

    def _live(self, until: float, heat: float) -> None:
        """Minute by minute up to now. After a long sleep only the last day counts."""
        self.at = max(self.at, until - 86400)
        while until - self.at > 1e-6:
            dt = min(MINUTE, until - self.at)
            h, t, m = dt / 3600, self.temp, self.walls
            self.temp += h * (0.08 * (outdoor(self.at) - t) + 0.5 * (m - t) + 0.0015 * sun(self.at) + heat)
            self.walls += h * ((t - m) / 15 + 0.0006 * sun(self.at))
            self.at += dt

    # ---------------------------------------------------- what a plan needs to know

    def _grow_up(self) -> list[tuple[float, ...]]:
        """A made-up past with an ordinary thermostat (on below 20 °C, off above 21.5 °C), in rows of 5 minutes. The room goes on from its end."""
        now, on, rows = self._wall(), False, []
        self.at = now - now % 86400 - PAST_DAYS * 86400
        while self.at + 300 <= now:
            at = self.at
            on = self.temp < 20 or (on and self.temp < 21.5)
            rows.append((at, self.temp, outdoor(at + 150), sun(at + 150), float(on)))
            self._live(at + 300, WARMS * on)
        return rows

    def before(self, days: int, step_s: int, until: float) -> dict[str, list[float]]:
        """That past, one row for each step: the temperature at its start, and the average of the rest."""
        each, rows = step_s // 300, [r for r in self._past if until - days * 86400 <= r[0] < until]
        rows = rows[len(rows) % each:]
        parts = [rows[i:i + each] for i in range(0, len(rows), each)]
        mean = {n: [sum(r[k] for r in p) / each for p in parts] for n, k in (("outdoor", 2), ("sun", 3), ("heat", 4))}
        return {"temp": [p[0][1] for p in parts], **mean, "cool": [0.0] * len(parts), "at": [p[0][0] for p in parts]}

    def coming(self, start: float, steps: int, step_s: int) -> dict[str, list[float]]:
        """The weather and the prices for some steps. They come from the same formula as the pretend weather, so they are never wrong."""
        mid = [start + (k + 0.5) * step_s for k in range(steps)]
        return {"outdoor": [outdoor(t) for t in mid], "sun": [sun(t) for t in mid], "price": [self._price(t) for t in mid]}

    # ---------------------------------------------------- the sensor

    def push(self, channel_id: str, per_s: float) -> None:
        if channel_id == self.channel:
            with self._lock:
                self._catch_up()
        super().push(channel_id, per_s)

    def _catch_up(self) -> None:
        rate = self._push.get(self.channel, 0.0)
        self._live(self._wall(), WARMS * ((rate > 0) - (rate < 0)))

    def inject(self, channel_id: str, kind: str, value: float | None, duration_s: float) -> None:
        if channel_id == self.channel and kind in ("hold", "release"):        # somebody chose a temperature: the room has it now, and then lives on
            with self._lock:
                self._catch_up()
                if kind == "hold":
                    self.temp = float(value)
                else:
                    self._active.pop(channel_id, None)
            return
        super().inject(channel_id, kind, value, duration_s)

    def _base(self, cid: str, now: float) -> float:
        if cid != self.channel:
            return super()._base(cid, now)
        self._catch_up()
        return self.temp

    def _shift(self, cid: str, now: float) -> float:
        return 0.0 if cid == self.channel else super()._shift(cid, now)
