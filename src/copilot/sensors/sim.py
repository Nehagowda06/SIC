"""Simulated sensors, with faults that can be injected while running.

options:
  seed: 1
  signals:
    <channel_id>: {base: 25, swing: 0.4, period_s: 900, noise: 0.05}
"""

from __future__ import annotations

import math
import random
import threading
import time
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from copilot.contracts import DeviceConfig, Origin, RawReading

from .base import BaseDriver

RECOVERY_S = 30.0
SETTLE_C_PER_S = 0.5 / 60          # how fast a room drifts back once nothing heats or cools it
MOST_MOVED_C = 6.0                 # no real unit cools or heats a room without end
GLIDE_S = 20.0                     # a room takes a moment to reach a value that somebody chose
KINDS = ("step", "ramp", "spike", "stuck", "dropout", "hang", "hold", "release")
NEEDS_VALUE = ("step", "ramp", "spike", "hold")


class Signal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base: float
    swing: float = 0
    period_s: float = 600
    noise: float = 0


@dataclass
class _Active:
    kind: str
    value: float
    start: float
    duration_s: float
    used: bool = False


class Driver(BaseDriver):
    origin = Origin.SIM

    def __init__(self, config: DeviceConfig, now=time.monotonic, sleep=time.sleep):
        super().__init__(config)
        self._now, self._sleep = now, sleep
        signals = config.options.get("signals", {})
        missing = [c.channel_id for c in config.channels if c.channel_id not in signals]
        if missing:
            raise ValueError(f"{config.device_id}: options.signals is missing {missing}")
        self._signals = {k: Signal.model_validate(v) for k, v in signals.items()}
        self._rng = random.Random(config.options.get("seed", 0))
        self._start = now()
        self._last: dict[str, float] = {}
        self._active: dict[str, list[_Active]] = {}
        self._push: dict[str, float] = {}         # degrees a second, from a simulated air conditioner
        self._moved: dict[str, tuple[float, float]] = {}       # (degrees moved so far, at what time)
        self._held: dict[str, tuple[float, float, float, float]] = {}     # (from, to, since when, until when)
        self._lock = threading.Lock()

    def inject(self, channel_id: str, kind: str, value: float | None, duration_s: float) -> None:
        """Called from the collector's thread."""
        if kind not in KINDS:
            raise ValueError(f"unknown injection {kind!r}; use one of {', '.join(KINDS)}")
        if kind in NEEDS_VALUE and value is None:
            raise ValueError(f"injection {kind!r} needs a value")
        with self._lock:
            if kind in ("hold", "release"):
                now, own = self._now(), self._signals[channel_id].base
                if kind == "release":
                    self._active.pop(channel_id, None)
                    value = own
                self._held[channel_id] = (self._base(channel_id, now), value, now, now + duration_s)
                self._moved.pop(channel_id, None)      # the air conditioner starts again from the new value
                return
            self._active.setdefault(channel_id, []).append(
                _Active(kind, value or 0.0, self._now(), duration_s))

    def push(self, channel_id: str, per_s: float) -> None:
        """Called by a simulated control, from the collector's thread."""
        with self._lock:
            self._push[channel_id] = per_s

    def _base(self, cid: str, now: float) -> float:
        """The value this channel moves around: its own, or the one somebody chose."""
        own = self._signals[cid].base
        if cid not in self._held:
            return own
        start, goal, since, until = self._held[cid]
        if now >= until:
            start, goal, since = goal, own, until
        return start + (goal - start) * min(1.0, (now - since) / GLIDE_S)

    def _shift(self, cid: str, now: float) -> float:
        rate, (moved, at) = self._push.get(cid, 0.0), self._moved.get(cid, (0.0, now))
        dt = now - at
        if rate:
            moved = max(-MOST_MOVED_C, min(MOST_MOVED_C, moved + rate * dt))
        else:
            moved -= math.copysign(min(abs(moved), SETTLE_C_PER_S * dt), moved)
        self._moved[cid] = (moved, now)
        return moved

    def read(self) -> list[RawReading]:
        return [self._read_channel(c.channel_id, c.resolution) for c in self.config.channels]

    def _read_channel(self, cid: str, resolution: float) -> RawReading:
        now = self._now()
        with self._lock:
            keep = [a for a in self._active.get(cid, [])
                    if now - a.start < a.duration_s + (RECOVERY_S if a.kind == "ramp" else 0)]
            self._active[cid] = keep
            active = list(keep)
            shift = self._shift(cid, now) if cid in self._push else 0.0
            base = self._base(cid, now)

        s = self._signals[cid]
        value = (base + shift + s.swing * math.sin(2 * math.pi * (now - self._start) / s.period_s)
                 + self._rng.gauss(0, s.noise))
        for a in active:
            t = now - a.start
            if a.kind == "hang":
                self._sleep(max(0.0, a.duration_s - t))
            elif a.kind == "dropout":
                return RawReading(channel_id=cid, value=None, error="simulated read failure")
            elif a.kind == "stuck" and cid in self._last:
                value = self._last[cid]
            elif a.kind == "step":
                value = a.value + self._rng.gauss(0, s.noise)
            elif a.kind == "ramp":
                # Rise for the first half, hold, then recover.
                rise = min(1.0, t / (a.duration_s / 2))
                fade = 1.0 if t < a.duration_s else 1 - (t - a.duration_s) / RECOVERY_S
                value += a.value * rise * fade
            elif a.kind == "spike" and not a.used:
                a.used = True
                value += a.value
        value = round(round(value / resolution) * resolution, 6)
        self._last[cid] = value
        return RawReading(channel_id=cid, value=value, raw=value)
