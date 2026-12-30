"""What a meter's hourly use says: the next 24 hours, and whether something stays on. Pure functions, no I/O but the weights.

The forecast is a weighted sum of what this meter did at the same hour on earlier days. The weights were worked out on public
readings (eval/energy.py), and are the same for every home. A forecast is never evidence for an answer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np

DAY = 24
BACK = 28 * DAY                    # hours that a forecast looks back
LAGS = (1, 2, 3, 4, 5, 6, 7, 14, 21, 28)          # days
NAMES = ("one", *(f"{n} days before" for n in LAGS), "usual hour", "usual hour before", "usual hour after",
         "usual hour on such days", "same weekday", "last day", "last week",
         "last hours")


@cache
def weights() -> dict:
    return json.loads(Path(__file__).with_name("energy.json").read_text(encoding="utf-8"))


def _mean(x: np.ndarray, axis) -> np.ndarray:
    """Without the missing values. NaN where all are missing."""
    n = np.isfinite(x).sum(axis)
    return np.where(n > 0, np.nansum(x, axis) / np.maximum(n, 1), np.nan)


def features(past: np.ndarray, start: int) -> tuple[np.ndarray, np.ndarray]:
    """past: (meters, 672 hours, the newest last). start: the hour of the week in which the forecast begins, Monday 0:00 is 0.

    Gives (meters, 24, features) as a share of each meter's average, and that average."""
    level = _mean(past, 1)
    days = (past / level[:, None]).reshape(len(past), 28, DAY)          # [.., d, h]: h hours after the start, 28 - d days before
    hour = _mean(days, 1)
    hour = np.where(np.isfinite(hour), hour, 1.0)
    weekend = lambda n: ((start + n * DAY + np.arange(DAY)) // DAY) % 7 >= 5  # noqa: E731
    same = np.stack([weekend(d - 28) == weekend(0) for d in range(28)])
    kind = _mean(np.where(same[None], days, np.nan), 1)
    week = _mean(days[:, [0, 7, 14, 21]], 1)
    kind, week = (np.where(np.isfinite(x), x, hour) for x in (kind, week))
    lags = [np.where(np.isfinite(days[:, 28 - n]), days[:, 28 - n], hour) for n in LAGS]
    flat = lambda x: np.repeat(np.where(np.isfinite(x), x, 1.0)[:, None], DAY, 1)  # noqa: E731
    recent = np.nan_to_num(_mean(days[:, -1, -3:] - hour[:, -3:], 1))[:, None] * np.exp(-np.arange(DAY) / 3)
    return np.stack([np.ones_like(hour), *lags, hour, np.roll(hour, 1, 1), np.roll(hour, -1, 1), kind, week,
                     flat(_mean(days[:, -1], 1)), flat(_mean(days[:, -7:].reshape(len(past), -1), 1)), recent], 2), level


def spread(past: np.ndarray) -> np.ndarray:
    """How much this meter's days differ, as a share of its average day."""
    days = _mean(past.reshape(len(past), 28, DAY), 2)
    middle = _mean(days, 1)
    return np.sqrt(_mean((days - middle[:, None]) ** 2, 1)) / middle


def predict(past: np.ndarray, start: int, kind: str) -> np.ndarray:
    """kWh for each of the next 24 hours of each meter. kind: home, or building for the sum of many."""
    x, level = features(past, start)
    return np.maximum(0, x @ np.array(weights()[kind]["weights"])) * level[:, None]


@dataclass(frozen=True)
class Forecast:
    hours: list[float]             # kWh for each of the next 24 hours
    total: float
    low: float                     # eight days in ten should end between these two
    high: float


def forecast(past: list[float | None], start: int, kind: str = "home", need_days: float = 14) -> Forecast | None:
    """past: hourly kWh, the newest last. None when there is too little to go by."""
    x = np.array([np.nan if v is None else v for v in past[-BACK:]], float)
    x = np.concatenate([np.full(BACK - len(x), np.nan), x])[None]
    if np.isfinite(x).sum() < need_days * DAY or not _mean(x, 1)[0] > 0:
        return None
    hours = predict(x, start, kind)[0]
    total, w = float(hours.sum()), weights()[kind]
    wide = float(_mean(x, 1)[0] * DAY * (w["wide"][0] + w["wide"][1] * spread(x)[0]))
    return Forecast([float(v) for v in hours], total, max(0.0, total - wide), total + wide)


# ------------------------------------------------------------------ something stays on

LOOK, USUAL, KNOWN = 3, 21, 14     # days that must all be higher, days before them, and how many of those must be known
AT_LEAST_KW, TIMES = 0.05, 1.5     # chosen on the development homes: about one alarm in a home each year


@dataclass(frozen=True)
class StaysOn:
    usual_kw: float                # what never went off before
    extra_kw: float                # what came on top
    days: int                      # for how many days up to now, at least LOOK
    limit_kw: float                # a day above this belongs to it


def always_on(day: np.ndarray | list[float]) -> float:
    """What never goes off, in kW: the average of the three hours of a day with the least use. NaN for a day with a gap."""
    return float(np.sort(day)[:3].mean()) if np.isfinite(day).all() else float("nan")


def stays_on(least: list[float]) -> StaysOn | None:
    """least: always_on() of whole days, the newest last."""
    x = np.array(least[-(USUAL + LOOK):], float)
    if len(x) < USUAL + LOOK or not np.isfinite(x[-LOOK:]).all():
        return None
    before = x[:USUAL][np.isfinite(x[:USUAL])]
    if len(before) < KNOWN:
        return None
    usual, high = np.quantile(before, [0.5, 0.9])
    limit = max(usual + AT_LEAST_KW, usual + TIMES * (high - usual))
    if x[-LOOK:].min() <= limit:
        return None
    days = next((n for n, v in enumerate(reversed(x)) if not v > limit), len(x))
    return StaysOn(float(usual), float(np.median(x[-LOOK:]) - usual), days, float(limit))


def still_on(least: list[float]) -> StaysOn | None:
    """The same, but it lasts until a day is back below the limit. Otherwise the extra use would soon count as usual."""
    now = None
    for n in range(USUAL + LOOK, len(least) + 1):
        kw = least[n - 1]
        if now and kw > now.limit_kw:
            recent = [v for v in least[n - LOOK:n] if v == v]
            now = StaysOn(now.usual_kw, float(np.median(recent)) - now.usual_kw, now.days + 1, now.limit_kw)
        elif now and kw != kw:                             # a day with a gap proves nothing
            now = StaysOn(now.usual_kw, now.extra_kw, now.days + 1, now.limit_kw)
        else:
            now = stays_on(least[:n])
    return now


__all__ = ["BACK", "DAY", "Forecast", "StaysOn", "always_on", "forecast", "predict", "stays_on", "still_on", "weights"]
