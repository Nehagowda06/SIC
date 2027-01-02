"""Central air units: reads the stored points of a unit and asks quality/air_unit.py which rules it broke. It only reads."""

from __future__ import annotations

from datetime import datetime

from copilot.contracts import AirUnitConfig, Inventory
from copilot.evidence.pack import duration
from copilot.quality import air_unit
from copilot.store import ApiStore, utc_now

from .service import Edge, Service

DAY_MIN = 24 * 60                  # how far back a unit is judged, in its own time
KIND = "air_unit_wrong"


def since_repair(s: ApiStore, unit: AirUnitConfig) -> float:
    """Minutes of the unit's own time that count: a day, or only the time since somebody repaired it."""
    done = next((o["updated_utc"] for o in s.work_orders() if o["kind"] == KIND and o["equipment_id"] == unit.unit_id and o["state"] == "done"), None)
    if done is None:
        return DAY_MIN
    ago = (datetime.fromisoformat(utc_now()) - datetime.fromisoformat(done)).total_seconds()
    return min(DAY_MIN, max(0.0, ago) / 60 * unit.speed)


def history(service: Service, s: ApiStore, inv: Inventory, unit: AirUnitConfig, minutes: float) -> list[air_unit.Step]:
    """Averages, oldest first. "at" is in minutes of the unit's own time, and now is 0. Openings go from 0 to 1."""
    clock, step = service.clock, service.policy.air_unit.step_min
    step_s = max(1, round(step * 60 / unit.speed))
    found: dict[int, air_unit.Step] = {}
    for point, channel_id in unit.points.items():
        newest = s.recent(channel_id, clock.boot_id, 1)
        if not newest or minutes < step:
            continue
        scale = 100 if inv.channel(channel_id).unit == "pct" else 1
        means = s.averages(channel_id, clock.boot_id, clock.mono_ns(), int(minutes * 60 / unit.speed), step_s, newest[0].origin)
        for n, value in means.items():
            found.setdefault(n, {"at": float(-(n + 1) * step)})[point] = value / scale
    return [found[n] for n in sorted(found, reverse=True)]


def broken(service: Service, s: ApiStore, inv: Inventory, unit: AirUnitConfig) -> list[air_unit.Broken]:
    return air_unit.check(history(service, s, inv, unit, since_repair(s, unit)), unit.design, service.policy.air_unit)


def words(service: Service, b: air_unit.Broken, unit: AirUnitConfig) -> str:
    """The sentence of a finding, with what was seen filled in."""
    seen, usual = b.seen, unit.design.coils_off.usual_c if unit.design.coils_off else unit.design.fan_heat_c
    values = {k: f"{v:.1f}" for k, v in seen.items()}
    values |= {k: f"{100 * seen[k]:.0f}%" for k in ("cooling", "heating", "damper") if k in seen}
    values["coil"] = f"{abs(seen['supply'] - seen['mixed'] - usual):.1f}"
    if "supply_set" in seen:
        values["off"] = f"{abs(seen['supply'] - seen['supply_set']):.1f}"
    return service.policy.causes.findings[b.sign].format(**values, time=duration((b.until - b.since) * 60))


def watched_long_enough(service: Service, s: ApiStore, e: Edge, unit_id: str) -> bool:
    """After a repair: a whole day of the unit's own time, in which it also ran steadily enough to be judged."""
    unit = e.inventory.air_unit(unit_id)
    if unit is None or since_repair(s, unit) < DAY_MIN:
        return False
    return air_unit.judged(history(service, s, e.inventory, unit, DAY_MIN), service.policy.air_unit)


def overview(service: Service) -> list[dict]:
    """For the page Equipment: the points of each unit now, and what the rules say about its last day."""
    with service.open() as s:
        e = service.edge(s)
        channels = service._channels(s, e) if e.inventory.air_units else []
        now = {c.channel.channel_id: c.current for c in channels}
        out = []
        for u in e.inventory.air_units:
            found = history(service, s, e.inventory, u, since_repair(s, u))
            hits = air_unit.check(found, u.design, service.policy.air_unit)
            out.append({
                "id": u.unit_id, "label": u.label, "zone_label": e.inventory.zones[u.zone_id].label, "speed": u.speed,
                "origin": service._origin([c for c in channels if c.channel.channel_id in u.points.values()]),
                "running": None if (f := now.get(u.points["fan"])) is None else f.value >= 0.5,
                "judged": air_unit.judged(found, service.policy.air_unit), "learned": u.design.coils_off is not None,
                "broken": [words(service, b, u) for b in hits],
                "points": [{"point": p, "value": round(o.value, 2) if (o := now.get(c)) else None, "unit": e.inventory.channel(c).unit}
                           for p, c in u.points.items()]})
        return out


__all__ = ["KIND", "broken", "overview", "since_repair", "watched_long_enough", "words"]
