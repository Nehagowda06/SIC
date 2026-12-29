"""How sure can we be about a reading? Our own small neural network, trained from nothing (training/doubt.ipynb).

For one sensor it looks at the last two hours, minute by minute, at the same quantity in the other rooms, and at what
the datasheet promises. It gives the range in which the true value most likely lies, and the chance that the sensor is
off by more than its datasheet allows. It never changes a reading, and it never touches a hazard channel.

It is a one-dimensional convolutional network with about 42,000 numbers for each quantity, kept in doubt.json. It needs
numpy, but no machine-learning library and no server. numpy is loaded with the first judgement, so a home without
readings does not pay for it.
"""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from statistics import median

KEEP_MIN = 120                   # minutes of history that count
MOST_OTHERS = 4                  # rooms to compare with
LAG_MIN = 3                      # another room may have reported a little earlier


@dataclass
class Minute:
    """One minute of one sensor. `at` counts minutes; `value` is the median, or None when nothing usable came."""

    at: int
    value: float | None
    noise: float = 0.0           # mean distance from the median
    failed: float = 0.0          # share of reads that failed
    doing: int = 0               # equipment that raises (1) or lowers (-1) this quantity here was running


@dataclass
class Doubt:
    low: float                   # nine times in ten the true value is between these two
    high: float
    wrong: float                 # chance that the sensor is off by more than its datasheet allows


@dataclass
class Track:
    """The recent past of one sensor, minute by minute."""

    minutes: deque[Minute] = field(default_factory=lambda: deque(maxlen=KEEP_MIN))
    _at: int | None = None
    _good: list[float] = field(default_factory=list)
    _bad: int = 0
    _doing: int = 0
    now: float | None = None
    now_s: float = 0.0

    def add(self, value: float | None, t_s: float, doing: int = 0) -> None:
        """Every reading, with None for one that cannot be used. `doing`: see Minute."""
        at = int(t_s // 60)
        if at != self._at:
            self._close()
            self._at = at
        self._doing = doing or self._doing
        if value is None:
            self._bad += 1
        else:
            self._good.append(value)
            self.now, self.now_s = value, t_s

    def _summary(self) -> Minute | None:
        if self._at is None or not (self._good or self._bad):
            return None
        mid = median(self._good) if self._good else None
        return Minute(self._at, mid, sum(abs(v - mid) for v in self._good) / len(self._good) if self._good else 0.0,
                      self._bad / (self._bad + len(self._good)), self._doing)

    def _close(self) -> None:
        if (m := self._summary()) is not None:
            self.minutes.append(m)
        self._good, self._bad, self._doing = [], 0, 0

    def seen(self) -> list[Minute]:
        m = self._summary()
        return [*self.minutes, m] if m else list(self.minutes)


def _line(minutes: list[Minute], end: int) -> list[Minute | None]:
    """The last two hours, one place for each minute. The newest minute is the last place."""
    out: list[Minute | None] = [None] * KEEP_MIN
    for m in minutes:
        if 0 <= end - m.at < KEEP_MIN:
            out[KEEP_MIN - 1 - (end - m.at)] = m
    return out


def _other(minutes: list[Minute], end: int) -> list[float | None]:
    line = [m.value if m else None for m in _line(minutes, end)]
    if line[-1] is None:         # the newest minute has just begun, and that room has not reported yet
        line[-1] = next((v for v in reversed(line[-1 - LAG_MIN:-1]) if v is not None), None)
    return line


def inputs(now: float, age_s: float, own: list[Minute | None], others: list[list[float | None]], accuracy: float,
           resolution: float, scale: float) -> tuple[list[list[float]], list[float]]:
    """What the network sees: seven lines over time, and eight single numbers. The notebook makes the same ones."""
    first = next((n for n, m in enumerate(own) if m), KEEP_MIN - 1)
    here = []
    for n in range(KEEP_MIN):
        values = [o[n] for o in others if o[n] is not None]
        here.append(median(values) if values else None)
    against = None if here[-1] is None else now - here[-1]
    lines: list[list[float]] = [[0.0] * KEEP_MIN for _ in range(7)]
    for n in range(first, KEEP_MIN):
        m = own[n]
        lines[2][n] = m.failed if m else 1.0
        lines[6][n] = float(m.doing) if m else 0.0
        if m is None or m.value is None:
            continue
        lines[0][n] = math.asinh((m.value - now) / scale)
        lines[1][n] = math.asinh(5 * m.noise / scale)
        lines[3][n] = 1.0
        if against is not None and here[n] is not None:
            lines[4][n] = math.asinh((m.value - here[n] - against) / scale)
            lines[5][n] = 1.0
    return lines, [accuracy / scale, resolution / scale, math.log1p(KEEP_MIN - 1 - first) / 5, min(age_s, 30.0) / 60,
                   min(sum(o[-1] is not None for o in others), MOST_OTHERS) / MOST_OTHERS,
                   math.asinh((against or 0.0) / scale), float(against is not None), 1.0]


@cache
def _file() -> dict:
    return json.loads(files("copilot.quality").joinpath("doubt.json").read_text(encoding="utf-8"))


def covers(quantity: str) -> bool:
    return quantity in _file()["nets"]


@cache
def _net(quantity: str) -> dict:
    """The network as arrays."""
    import numpy as np
    net = _file()["nets"][quantity]
    pair = lambda p: (np.asarray(p[0], dtype=np.float32), np.asarray(p[1], dtype=np.float32))  # noqa: E731
    return {**net, "start": pair(net["start"]), "dense": [pair(p) for p in net["dense"]],
            "blocks": [(pair(norm), pair(wide), pair(point), gap) for norm, wide, point, gap in net["blocks"]]}


def _softplus(x: float) -> float:
    return x if x > 30 else math.log1p(math.exp(x))


def run(net: dict, lines: list[list[float]], single: list[float]) -> list[float]:
    """The same steps as BigCNN in the notebook. Each block looks twice as far back as the one before it."""
    import numpy as np

    def conv(x, weights, gap=1):
        kernels, bias = weights
        width, length = kernels.shape[2], x.shape[1]
        reach = gap * (width // 2)
        padded = np.pad(x, ((0, 0), (reach, reach)))
        return sum(kernels[:, :, k] @ padded[:, k * gap:k * gap + length] for k in range(width)) + bias[:, None]

    def norm(x, weights):
        parts = x.reshape(net["groups"], -1)
        parts = (parts - parts.mean(1, keepdims=True)) / np.sqrt(parts.var(1, keepdims=True) + 1e-5)
        return parts.reshape(x.shape) * weights[0][:, None] + weights[1][:, None]

    one = np.asarray(single, dtype=np.float32)
    x = conv(np.vstack([np.asarray(lines, dtype=np.float32), np.repeat(one[:, None], KEEP_MIN, 1)]), net["start"])
    for scale, wide, point, gap in net["blocks"]:
        x = x + conv(np.maximum(conv(np.maximum(norm(x, scale), 0), wide, gap), 0), point)
    x = np.concatenate([x.mean(1), x.max(1), x[:, -1], one])
    (w1, b1), (w2, b2) = net["dense"]
    return (w2 @ np.maximum(w1 @ x + b1, 0) + b2).tolist()


def judge(quantity: str, track: Track, others: list[Track], now_s: float, accuracy: float | None,
          resolution: float) -> Doubt | None:
    """None when we have no network for this quantity, no accuracy from a datasheet, or no reading."""
    if track.now is None or accuracy is None or not covers(quantity):
        return None
    net, seen = _net(quantity), track.seen()
    end, scale = seen[-1].at, net["scale"]
    middle, below, above, odds = run(net, *inputs(
        track.now, now_s - track.now_s, _line(seen, end), [_other(o.seen(), end) for o in others][:MOST_OTHERS],
        accuracy, resolution, scale))
    wrong = 1 / (1 + math.exp(-max(-30.0, min(30.0, odds))))
    # The range is a little wider than the network says, by an amount measured on weeks it had not seen.
    widen = net["widen"][(wrong >= _file()["fairly"]) + (wrong >= _file()["unsure"])]
    return Doubt(track.now + scale * (min(0.0, middle - _softplus(below)) - widen),
                 track.now + scale * (max(0.0, middle + _softplus(above)) + widen), wrong)
