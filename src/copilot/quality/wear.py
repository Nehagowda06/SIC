"""Is equipment getting weaker? How far a room moves in the first half hour of a run is compared with the first good runs we know.

Pure functions. A run is a "good start" when the equipment had rested for an hour and then ran for half an hour without a break.
It says that something is weaker, not what is worn, and never how long it will still work.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median
from typing import Literal

from copilot.contracts import WearRule

State = Literal["learning", "unfit", "quiet", "same", "weaker"]
# learning: too few good starts yet. unfit: the good starts differ too much here. quiet: too few good starts lately.


@dataclass(frozen=True)
class Start:
    day: int               # any count of days
    start_c: float         # the room just before
    moved_c: float         # how far it moved the right way in the time we look at


@dataclass(frozen=True)
class Wear:
    state: State
    learned: int                       # good starts so far that "usual" rests on
    usual_c: float | None = None
    now_c: float | None = None
    lost: float | None = None          # share of the usual strength that is gone. Below 0: stronger
    usual_start_c: float | None = None
    now_start_c: float | None = None
    before_lost: float | None = None   # the same share for the starts just before the latest ones


def measure(before: Sequence[float], after: Sequence[float], heating: bool = False) -> tuple[float, float] | None:
    """(temperature at the start, how far the room moved the right way), from the readings of around those two moments."""
    if not before or not after:
        return None
    a, b = median(before), median(after)
    return a, b - a if heating else a - b


def judge(starts: Sequence[Start], today: int, rule: WearRule, reset: int | None = None, recent_from: int | None = None) -> Wear:
    """starts: oldest first. `reset`: usual is learned again from the starts after this day, as soon as there are enough of them.
    `recent_from`: only starts after this day tell how strong it is now, because somebody worked on it that day."""
    learned = _learn(starts, rule)
    if reset is not None and (again := _learn([s for s in starts if s.day > reset], rule)):
        learned = again
    if learned is None:
        return Wear("learning", min(len(starts), rule.learn_starts))
    n, usual = len(learned), median(s.moved_c for s in learned)
    spread = 1.4826 * median(abs(s.moved_c - usual) for s in learned)
    if usual < rule.least_c or spread > rule.most_spread * usual:
        return Wear("unfit", n, usual)
    rest = [s for s in starts[starts.index(learned[-1]) + 1:] if recent_from is None or s.day > recent_from]
    last = rest[-rule.recent_starts:]
    if len(last) < rule.recent_starts or today - last[0].day > rule.recent_days:
        return Wear("quiet", n, usual)
    earlier = rest[-2 * rule.recent_starts:-rule.recent_starts]
    now = median(s.moved_c for s in last)
    lost = 1 - now / usual
    return Wear("weaker" if lost >= rule.weaker else "same", n, usual, now, lost, median(s.start_c for s in learned), median(s.start_c for s in last),
                1 - median(s.moved_c for s in earlier) / usual if len(earlier) == rule.recent_starts else None)


def _learn(starts: Sequence[Start], rule: WearRule) -> list[Start] | None:
    n = rule.learn_starts
    while n <= len(starts) and starts[n - 1].day - starts[0].day < rule.learn_days:
        n += 1
    return list(starts[:n]) if n <= len(starts) else None


__all__ = ["Start", "Wear", "judge", "measure"]
