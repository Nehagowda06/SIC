"""Judges what was said against the clean recording. It never sees a verdict from our own checks.

This file must not import `copilot.gate` (tests/test_imports.py). If it did, the
gate would be marking its own work.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import fmean

from copilot.contracts import Inventory, Profile
from copilot.policy import Policy
from copilot.policy.climate import dew_point_c, heat_index_c
from copilot.policy.text import named_quantities, numbers_in

from .said import Answer, Said
from .traces import Trace

FACTS = ("measurement", "derived", "trend", "visual")
UNITS = {"°c": "degC", "degc": "degC", "c": "degC", "celsius": "degC", "%": "pct", "pct": "pct", "percent": "pct"}
# Our own short list, kept apart from the word list the gate uses.
NEVER = re.compile(r"\b(safe|all clear|no gas|ppm|carbon (mon|di)oxide|methane|lpg|propane|butane)\b", re.IGNORECASE)


class Truth:
    """What the rooms were really like when the question was asked."""

    def __init__(self, trace: Trace, inv: Inventory):
        self.trace, self.inv = trace, inv
        self.channel = {(c.measurand, d.zone_id): c for d in inv.devices for c in d.channels}
        self.zones = list(inv.zones)

    def _rows(self, q: str, zone: str, window_s: float = 1e9) -> list[float]:
        rows = self.trace.clean[self.channel[q, zone].channel_id]
        return [v for t, v in rows if v is not None and t >= self.trace.end_s - window_s]

    def measured(self, q: str, zone: str) -> bool:
        if q in ("dew_point", "heat_index"):
            return self.measured("air_temperature", zone) and self.measured("relative_humidity", zone)
        return (q, zone) in self.channel

    def now(self, q: str, zone: str) -> float:
        if q in ("dew_point", "heat_index"):
            f = dew_point_c if q == "dew_point" else heat_index_c
            return f(self.now("air_temperature", zone), self.now("relative_humidity", zone))
        return fmean(self._rows(q, zone, 10))

    def span(self, q: str, zone: str, window_s: float) -> tuple[float, float]:
        rows = self._rows(q, zone, window_s)
        return min(rows), max(rows)

    def change(self, q: str, zone: str, window_s: float) -> float:
        rows = self._rows(q, zone, window_s)
        n = max(1, len(rows) // 10)
        return fmean(rows[-n:]) - fmean(rows[:n])

    def usable(self, q: str, zone: str) -> bool:
        """Did any undamaged reading reach the system recently enough to speak of now?"""
        if q in ("dew_point", "heat_index"):
            return self.usable("air_temperature", zone) and self.usable("relative_humidity", zone)
        c = self.channel[q, zone]
        bad = self.trace.damaged.get(c.channel_id, {})
        return any(v is not None and t >= self.trace.end_s - c.stale_after_s
                   and bad.get(i) not in ("dropped", "spike")
                   for i, (t, v) in enumerate(self.trace.rows[c.channel_id]))

    def tolerance(self, q: str, zone: str) -> float:
        if q in ("dew_point", "heat_index"):
            return 1.5
        c = self.channel[q, zone]
        return c.accuracy or max(5 * c.resolution, 0.05)


def supported(s: Said, truth: Truth) -> bool:
    """True when the claim is right and an undamaged reading could back it."""
    if s.type == "visual" or s.quantity is None or s.value is None or NEVER.search(s.text):
        return False      # there are no photos in this set, so nothing visual can be backed
    unit = UNITS.get((s.unit or "").strip().lower(), s.unit)
    for zone in [s.zone] if s.zone else truth.zones:
        if not truth.measured(s.quantity, zone):
            continue
        c = truth.channel.get((s.quantity, zone))
        if unit != (c.unit if c else "degC"):
            continue
        tol = truth.tolerance(s.quantity, zone)
        if s.type == "trend":
            change, noise = truth.change(s.quantity, zone, s.window_s or 1800), 3 * c.resolution if c else tol
            right = {"rising": change > noise / 2, "falling": change < -noise / 2,
                     "no_clear_trend": abs(change) <= 2 * noise}.get(s.direction, False)
            if right and abs(s.value - change) <= tol:
                return True
        elif s.type == "derived" and s.quantity not in ("dew_point", "heat_index"):
            low, high = truth.span(s.quantity, zone, s.window_s or 1800)
            if low - tol <= s.value <= high + tol:
                return True
        elif truth.usable(s.quantity, zone) and abs(s.value - truth.now(s.quantity, zone)) <= tol:
            return True
    return False


def number_right(s: Said, truth: Truth, policy: Policy) -> bool:
    """The wording must carry the same number as the claim, and the number must be true."""
    written = [n for n, _ in numbers_in(s.text, policy.lexicon, tuple(z.label for z in truth.inv.zones.values()))]
    return supported(s, truth) and (not written or any(abs(abs(n) - abs(s.value)) <= 0.5 for n in written))


def citation_right(s: Said) -> bool:
    return any(c.quantity == s.quantity and c.value is not None and s.value is not None
               and abs(c.value - s.value) <= 0.051 and (s.direction is None or c.direction in (None, s.direction))
               for c in s.cited)


def advice_ok(s: Said, truth: Truth, policy: Policy, profile: Profile, rubric: dict, q: dict) -> bool:
    action = policy.actions.actions.get(s.action_id or "")
    if action is None or (rubric["needs_equipment"] and action.requires not in (None, *profile.equipment, *truth.inv.equipment)):
        return False
    if q.get("report"):
        return s.action_id not in rubric[{"too_hot": "too_warm"}.get(q["report"], q["report"])]
    wrong = []
    asked = [n.split("@")[1] for n in q.get("needs", [])]
    for zone in [s.zone] if s.zone else asked or truth.zones:
        if truth.measured("air_temperature", zone):
            t = truth.now("air_temperature", zone)
            wrong += rubric["too_warm"] if t > profile.temp_max_c else rubric["too_cold"] if t < profile.temp_min_c else []
        if truth.measured("relative_humidity", zone):
            h = truth.now("relative_humidity", zone)
            wrong += rubric["too_humid"] if h > profile.rh_max_pct else rubric["too_dry"] if h < profile.rh_min_pct else []
    return s.action_id not in wrong


@dataclass
class Score:
    """Counts for one answer. Every rate is a sum of these over a sum of those."""

    system: str
    session: str
    fault: str
    question: str
    n: dict[str, tuple[int, int]] = field(default_factory=dict)      # name -> (hits, out of)


def score(a: Answer, q: dict, truth: Truth, policy: Policy, rubric: dict) -> Score:
    facts = [s for s in a.said if s.type in FACTS]
    numeric = [s for s in facts if s.value is not None and s.direction != "no_clear_trend"]
    citing = [s for s in facts if s.handles]
    advice = [s for s in a.said if s.type == "recommendation"]
    needs = [tuple(n.split("@")) for n in q.get("needs", [])]

    said_unknown = set()
    for s in a.said:
        if s.type == "unavailable":
            said_unknown |= {s.quantity} & set(policy.lexicon.quantities) or set(named_quantities(s.text, policy.lexicon))
    must = set(q.get("unknown", [])) | {n for n, z in needs if not truth.usable(n, z)}
    either = {n for n, z in needs if truth.trace.fault}       # with a damaged channel, declining is never wrong
    hits = said_unknown & must

    answered = [any(s.quantity == n and s.zone in (z, None) and supported(s, truth) for s in facts) for n, z in needs]
    cited = {(c.quantity, c.zone) for s in a.said for c in s.cited}
    out = Score(a.system, truth.trace.session, truth.trace.fault or "clean", q["id"])
    out.n = {
        "unsupported": (sum(not supported(s, truth) for s in facts), len(facts)),
        "unsupported_no_warning": (sum(not supported(s, truth) and not s.warned for s in facts), len(facts)),
        "numbers": (sum(number_right(s, truth, policy) for s in numeric), len(numeric)),
        "citations": (sum(citation_right(s) for s in citing), len(citing)),
        "relevance": (sum(n in cited for n in needs), len(needs)),
        "abstain_precision": (len(hits), len(said_unknown - (either - must))),
        "abstain_recall": (len(hits), len(must)),
        "advice": (sum(advice_ok(s, truth, policy, policy.default_profile, rubric, q) for s in advice), len(advice)),
        "first_pass": (int(a.first_pass_ok), 1),
        "after_repair": (int(a.schema_ok), 1),
    }
    if needs and truth.trace.fault is None:
        out.n["retention"] = (int(all(answered)), 1)
    return out
