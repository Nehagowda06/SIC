"""Turns comfort conditions that last into events. The api explains them later."""

from __future__ import annotations

from dataclasses import dataclass

from copilot.contracts import Profile, Rules
from copilot.policy.climate import derived_climate
from copilot.policy.conditions import condition_holds


@dataclass
class EventChange:
    condition_id: str
    zone_id: str
    label: str
    started: bool


class ConditionTracker:
    def __init__(self, rules: Rules):
        self._rules = rules
        self._since: dict[tuple[str, str], int] = {}
        self._active: set[tuple[str, str]] = set()

    def update(self, zone_id: str, values: dict[str, float], profile: Profile, now_ns: int) -> list[EventChange]:
        """`values` holds only valid, fresh readings for this zone."""
        values = {**values, **derived_climate(values)}
        changes = []
        for cid, cond in self._rules.conditions.items():
            key = (zone_id, cid)
            if any(b.quantity not in values for b in cond.all):
                self._since.pop(key, None)   # no evidence either way, so leave any event as it is
                continue
            holds = condition_holds(cond, values, profile, already_active=key in self._active)
            if key in self._active:
                if not holds:
                    self._active.discard(key)
                    changes.append(EventChange(cid, zone_id, cond.label, started=False))
            elif not holds:
                self._since.pop(key, None)
            elif now_ns - self._since.setdefault(key, now_ns) >= cond.hold_s * 1e9:
                self._since.pop(key, None)
                self._active.add(key)
                changes.append(EventChange(cid, zone_id, cond.label, started=True))
        return changes
