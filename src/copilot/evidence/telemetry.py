"""Readings with no quality flags and no evidence handles: what a model gets without our pack.

Only the comparison systems use this (DESIGN.md section 10).
"""

from __future__ import annotations

from copilot.contracts import Inventory
from copilot.policy import Policy

from .router import route

POINTS = 40


def _thin(rows: list, points: int) -> list:
    """Evenly spaced, and always the newest one."""
    step = max(1, -(-len(rows) // points))
    return rows[::-1][::step][::-1]


def raw_telemetry(store, inventory: Inventory, policy: Policy, boot_id: str, now_ns: int, window_s: int) -> list[dict]:
    """System A's input: every channel, bad readings included, with nothing to say they are bad."""
    out = []
    for d in inventory.devices:
        for c in d.channels:
            newest = store.recent(c.channel_id, boot_id, 1)
            rows = store.window(c.channel_id, boot_id, now_ns - window_s * 10**9, newest[0].origin) if newest else []
            out.append({
                "room": inventory.zones[d.zone_id].label, "sensor": d.model,
                "measures": policy.quantity_label(c.measurand), "quantity": c.measurand, "unit": c.unit,
                "readings_as_seconds_ago_and_value": [
                    [round((now_ns - o.mono_ns) / 1e9), o.value] for o in _thin(rows, POINTS)],
            })
    return out


def retrieved_records(store, inventory: Inventory, policy: Policy, boot_id: str, now_ns: int, window_s: int,
                      question: str) -> list[dict]:
    """System B's input: the records that match the question, each with an ID to cite."""
    r = route(question, inventory, policy.lexicon)
    out = []
    for d in inventory.devices:
        for c in d.channels:
            if d.zone_id not in r.zones or not set(c.may_claim) & set(r.quantities):
                continue
            newest = store.recent(c.channel_id, boot_id, 1)
            rows = store.window(c.channel_id, boot_id, now_ns - window_s * 10**9, newest[0].origin) if newest else []
            for o in _thin(rows, POINTS // 2):
                out.append({"id": f"R{len(out) + 1}", "room": inventory.zones[d.zone_id].label, "zone_id": d.zone_id,
                            "quantity": c.measurand, "value": o.value, "unit": c.unit,
                            "seconds_ago": round((now_ns - o.mono_ns) / 1e9)})
    return out
