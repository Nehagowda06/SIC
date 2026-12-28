"""From the numbers of our own network (quality/doubt.py) to one of three plain words. Shared by edge and api."""

from __future__ import annotations

from copilot.contracts import Certainty, CertaintyRule, Flag

ODD = frozenset({Flag.STUCK, Flag.DRIFT_CANDIDATE})


def certainty_of(low: float, high: float, wrong: float, accuracy: float, resolution: float, rule: CertaintyRule,
                 flags=()) -> Certainty:
    if wrong >= rule.unsure_from or ODD & set(flags):
        return "unsure"
    # A range much wider than the datasheet's own is a doubt too, even when nothing points to a fault.
    if wrong >= rule.fairly_from or high - low > rule.wide * (2 * accuracy + resolution):
        return "fairly"
    return "sure"
