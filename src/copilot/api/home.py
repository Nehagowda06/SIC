"""What the resident monitor shows: rooms in plain words, and nothing technical."""

from __future__ import annotations

from copilot.contracts import EvidenceItem, Inventory, Origin
from copilot.evidence import ChannelNow
from copilot.evidence.pack import duration, zone_values
from copilot.evidence.router import OUR_LIMITS
from copilot.gate.render import how_sure
from copilot.policy import Policy
from copilot.policy.climate import heat_index_c
from copilot.policy.conditions import active_conditions
from copilot.policy.text import unit_label

CLIMATE = ("air_temperature", "relative_humidity")


def rooms(inventory: Inventory, channels: list[ChannelNow], policy: Policy, profile, alerts,
          climate: dict[str, dict], switches: dict[str, list[dict]] | None = None,
          shapes: dict[str, dict] | None = None) -> list[dict]:
    """`shapes`: how a plan of the building draws these rooms. Then a room it does not show is set beside the others."""
    return [_room(z, cfg, [c for c in channels if c.zone_id == z], policy, profile, alerts) | {
        **({"plan": shapes.get(z) or _beside(cfg)} if shapes else {}), "climate": climate.get(z), "switches": (switches or {}).get(z, [])}
            for z, cfg in inventory.zones.items()]


def _beside(cfg) -> dict | None:
    """The sketch of a room that the plan does not show. Where it is on the sketch means nothing in the plan."""
    return cfg.plan.model_dump() | {"openings": [], "beside": True} if cfg.plan else None


def _room(zone_id: str, cfg, channels: list[ChannelNow], policy: Policy, profile, alerts) -> dict:
    values = zone_values(channels, zone_id)
    if all(q in values for q in CLIMATE):
        values["heat_index"] = heat_index_c(*(values[q] for q in CLIMATE))
    active = active_conditions(policy.rules, values, profile)
    # What would be wrong here if the readings we doubt were right.
    maybe = [x for x in active_conditions(policy.rules, zone_values(channels, zone_id, doubted=True), profile)
             if x not in active]
    readings = [_reading(c, policy) for c in channels if not c.channel.hazard]
    gas = [c for c in channels if c.channel.hazard]
    open_kinds = {a.kind for a in alerts if a.zone_id == zone_id and a.state == "active"}
    return {
        "zone_id": zone_id, "label": cfg.label,
        "plan": cfg.plan.model_dump() if cfg.plan else None,
        "readings": readings,
        "summary": _summary(values, active, readings, policy),
        "conditions": active, "maybe": maybe,
        "gas": ("none" if not gas else "elevated" if "GAS_RESPONSE_ELEVATED" in open_kinds
                else "unavailable" if "GAS_MONITORING_UNAVAILABLE" in open_kinds else "watching"),
    }


def _reading(c: ChannelNow, policy: Policy) -> dict:
    ch = c.channel
    value = round(c.current.value, ch.decimals) if c.current else None
    return {
        "quantity": ch.measurand,
        "label": ch.label or policy.quantity_label(ch.measurand),
        "value": value,
        "decimals": min(ch.decimals, 1 if ch.measurand == "air_temperature" else 0) if ch.measurand in CLIMATE else ch.decimals,
        "state": (ch.state_labels or {}).get(int(value)) if value is not None else None,
        "unit": unit_label(ch.unit, policy.lexicon),
        "why_unknown": None if c.current else c.reason,
        "certainty": c.certainty, "how_sure": how_sure(c.certainty, c.low, c.high, ch.unit, policy),
    }


def _summary(values: dict, active: list[str], readings: list[dict], policy: Policy) -> str:
    known = [q for q in CLIMATE if q in values]
    unknown = [r["label"].lower() for r in readings if r["quantity"] in CLIMATE and r["value"] is None]
    doubted = [r["label"].lower() for r in readings if r["quantity"] in CLIMATE and r["certainty"] == "unsure"]
    if not known:
        return f"I am not sure about the {' and the '.join(doubted)} here." if doubted else "I cannot tell how this room is right now."
    if "hot_and_humid" in active:
        active = ["hot_and_humid"]          # says both at once
    # With a reading missing or in doubt, only the other one may be called within the range.
    fine = "Within your preferred range"
    if doubted or unknown:
        fine = f"The {next(r['label'].lower() for r in readings if r['quantity'] == known[0])} is within your preferred range"
    parts = [policy.rules.conditions[c].label for c in active] or [fine]
    text = parts[0] + "".join(f", and {p[0].lower()}{p[1:]}" for p in parts[1:]) + "."
    if doubted:
        return f"{text} I am not sure about the {doubted[0]}."
    return f"{text} I do not know the {unknown[0]}." if unknown else text


def basis(item: EvidenceItem) -> str:
    """Where a statement comes from, in one plain sentence."""
    if item.kind == "measured":
        return f"{item.zone_label} sensor, read {duration(item.age_s or 0)} before you asked."
    if item.kind == "derived" and item.window_s:
        return f"Worked out from {item.n_used} readings over {round(item.window_s / 60)} minutes."
    if item.kind == "derived":
        return f"Worked out from the temperature and humidity in {item.zone_label}."
    if item.kind == "setting":
        return "What was set on this screen, or by Auto."
    if item.kind == "document":
        return f"“{item.label}”, page {item.page}. No sensor had a part in this."
    if item.quantity in OUR_LIMITS:
        return "This is a limit of what I can do, not a reading."
    return {"occupant_report": "What you told me.", "profile": "Your preferences.", "visual": "Your photo.",
            "unavailable": "There is no reading I can use for this."}[item.kind]


def history(store, inventory: Inventory, clock, window_s: int, step_s: int, since_s: float) -> dict:
    """Room averages step by step, oldest first. A gap stays a gap. Nothing older than `since_s` seconds is given."""
    now, steps = clock.mono_ns(), window_s // step_s
    out: dict[str, dict[str, list]] = {}
    origin = Origin.LIVE
    for d in inventory.devices:
        for c in d.channels:
            if c.measurand not in CLIMATE or c.measurand in out.get(d.zone_id, {}):
                continue
            newest = store.recent(c.channel_id, clock.boot_id, 1)
            origin = newest[0].origin if newest else origin
            found = store.averages(c.channel_id, clock.boot_id, now, window_s, step_s, origin)
            out.setdefault(d.zone_id, {})[c.measurand] = [
                round(found[n], 1) if n in found and (n + 1) * step_s <= since_s else None for n in range(steps - 1, -1, -1)]
    return {"step_s": step_s, "steps": steps, "origin": origin.value, "rooms": out}
