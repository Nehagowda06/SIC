"""Which comfort conditions hold right now. Pure, and shared by edge and api."""

from __future__ import annotations

from copilot.contracts import Bound, Condition, Profile, Rules


def _limit(spec: float | str, profile: Profile) -> float:
    if isinstance(spec, str):
        prefix, _, field = spec.partition(".")
        if prefix != "profile" or field not in Profile.model_fields:
            raise ValueError(f"unknown reference {spec!r} in rules.yaml")
        return float(getattr(profile, field))
    return float(spec)


def _bound_holds(b: Bound, value: float, profile: Profile, slack: float) -> bool:
    if b.above is not None:
        return value > _limit(b.above, profile) - slack
    return value < _limit(b.below, profile) + slack


def condition_holds(
    cond: Condition, values: dict[str, float], profile: Profile, already_active: bool = False
) -> bool:
    """`already_active` applies the margin, so a value on the edge does not flicker."""
    slack = cond.margin if already_active else 0.0
    return all(
        b.quantity in values and _bound_holds(b, values[b.quantity], profile, slack)
        for b in cond.all
    )


def active_conditions(rules: Rules, values: dict[str, float], profile: Profile) -> list[str]:
    return [cid for cid, c in rules.conditions.items() if condition_holds(c, values, profile)]


def limits_valid(rules: Rules, profile: Profile) -> None:
    """Resolve every reference once, so a typo in rules.yaml fails at startup."""
    for c in rules.conditions.values():
        for b in c.all:
            _limit(b.above if b.above is not None else b.below, profile)
