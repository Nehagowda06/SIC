"""Values computed from observations. Pure functions with a version, so any result
can be recomputed from the rows it came from."""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import fmean, median

from copilot.contracts import Direction, Flag, Observation, Quality

FUNCTION_VERSION = "3"


@dataclass
class Window:
    """The usable part of a stretch of readings, with a count of what was left out."""

    points: list[tuple[float, float]] = field(default_factory=list)   # (seconds, value)
    first_id: int = 0
    last_id: int = 0
    n_excluded: int = 0
    flags: set[Flag] = field(default_factory=set)

    @property
    def span_s(self) -> float:
        return self.points[-1][0] - self.points[0][0] if len(self.points) > 1 else 0.0


def usable(rows: list[Observation]) -> Window:
    w = Window()
    for o in rows:
        if o.quality == Quality.INVALID:
            w.n_excluded += 1
            continue
        w.points.append((o.mono_ns / 1e9, o.value))
        w.flags |= set(o.flags)
        w.first_id = w.first_id or o.id
        w.last_id = o.id
    return w


def trend(w: Window, min_change: float) -> tuple[float, Direction]:
    """How much higher or lower the end of the window is than its start.

    People read "rose by 2 degrees over 30 minutes" as now against then, so that is
    what is computed. A slope fitted through the window can point the other way when
    the value went up and came back. Medians over the first and last stretch keep
    sensor noise and single bad readings from deciding it.

    When the value has just leapt, the last stretch is mostly older than the leap. Then
    there is no clear trend, or "fell by 2500" could stand beside a value that just shot up.
    """
    first_s, last_s = w.points[0][0], w.points[-1][0]
    stretch = min(120.0, w.span_s / 5)
    start = median(v for t, v in w.points if t <= first_s + stretch)
    end = median(v for t, v in w.points if t >= last_s - stretch)
    change = end - start
    now = median(v for _, v in w.points[-5:])
    leapt = abs(now - end) > max(min_change, abs(change) / 2)
    if abs(change) < min_change or leapt:
        return change, "no_clear_trend"
    return change, "rising" if change > 0 else "falling"


STATS = {"mean": fmean, "min": min, "max": max}


def statistic(name: str, w: Window) -> float:
    return STATS[name]([v for _, v in w.points])
