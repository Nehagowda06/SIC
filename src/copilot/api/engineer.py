"""What an engineer needs to watch, fix and know, for every home at once: faults, equipment, the AI and the system itself.

Building control systems split this work the same way: alarms ranked in four levels, a list of points, trends, equipment,
and the state of the system. Everything here only reads. The words about each fault are in config/faults.yaml.
"""

from __future__ import annotations

import os
import platform
import statistics
import time
from datetime import datetime, timedelta

from copilot.policy.climate import dew_point_c
from copilot.policy.needs import NO_HELP
from copilot.sensors import registry
from copilot.sensors.network import what_it_said
from copilot.store import ApiStore, utc_now

from . import air_units, cameras, meters, sounds, wear
from .boards import Boards
from .building import BOARD_SILENT_S, Building, Home
from .service import Edge, EdgeNotReady, Service

DAY_S, HOUR_S = 86400, 3600
FAILS_FROM, FAILS_OF = 0.5, 5         # a model that fails half of its last answers, once there are five
SEEN_AS = {"OUT_OF_RANGE": "out_of_range", "SPIKE": "spike", "STUCK": "stuck", "DRIFT_CANDIDATE": "drift", "WARMING_UP": "warming_up"}
STARTED = time.time()


def _seconds_ago(ts_utc: str, now: datetime) -> float:
    return max(0.0, (now - datetime.fromisoformat(ts_utc)).total_seconds())


def runs(rows: list[dict], running: tuple[str, ...], window_s: float, now: datetime, until_s: float = 0.0) -> list[tuple[float, float]]:
    """When something ran, as (from, to) in seconds ago. `rows` is its log, oldest first. `until_s` is how long ago the edge
    process was last heard: what happened after that is not known, so it does not count."""
    out, since = [], None
    for r in rows:
        ago = _seconds_ago(r["ts_utc"], now)
        if r["doing"] in running and since is None:
            since = ago
        elif r["doing"] not in running and since is not None:
            out.append((since, ago))
            since = None
    if since is not None:
        out.append((since, min(until_s, since)))
    return [(round(min(a, window_s), 1), round(b, 1)) for a, b in out if b < window_s]


# ------------------------------------------------------------------- equipment

def equipment(service: Service) -> list[dict]:
    """Everything that can be set or switched: what it does, why, and how hard it worked in the last day."""
    now = datetime.fromisoformat(utc_now())
    since = (now - timedelta(seconds=DAY_S)).isoformat(timespec="milliseconds")
    with service.open() as s:
        e = service.edge(s)
        heard = 0.0 if e.running else e.heartbeat_age_s if e.heartbeat_age_s is not None else DAY_S
        climate, switches, plans = service._climate(s, e), service._switches(s, e), s.day_plans()
        temps = {c.channel.channel_id: c for c in service._channels(s, e)}
        out = []
        for c in e.inventory.controls:
            log, view = s.equipment_log("climate_log", c.zone_id, since), climate[c.zone_id]
            ran = runs(log, ("cooling", "heating"), DAY_S, now, heard)
            t = temps[c.channel_id].current
            out.append({"id": c.control_id, "label": c.label, "zone_id": c.zone_id, "zone_label": e.inventory.zones[c.zone_id].label,
                        "driver": c.driver, "wiring": c.bus, "target": view["target_c"], "temp": round(t.value, 1) if t else None,
                        "doing": view["doing"], "reason": view["reason"], "auto": view["auto"], "limits": [c.min_c, c.max_c],
                        "rest_s": c.min_switch_s, "helps_within_s": c.helps_within_s, "runs": ran, "log": _log(log),
                        "strength": wear.view(service, s, e.inventory, c),
                        "ahead": {k: plans[c.control_id]["plan"][k] for k in ("error_c", "days", "start")} if c.plan_ahead and c.control_id in plans
                        else {} if c.plan_ahead else None})
        for w in e.inventory.switches:
            log = s.equipment_log("switch_log", w.switch_id, since)
            view = next(x for x in switches[w.zone_id] if x["switch_id"] == w.switch_id)
            out.append({"id": w.switch_id, "label": w.label, "zone_id": w.zone_id, "zone_label": e.inventory.zones[w.zone_id].label,
                        "driver": w.driver, "wiring": w.bus, "target": None, "temp": None, "doing": view["doing"], "reason": view["reason"],
                        "auto": view["auto"], "limits": None, "rest_s": None, "helps_within_s": None,
                        "runs": runs(log, ("on",), DAY_S, now, heard), "log": _log(log), "strength": None, "ahead": None})
        for x in out:
            x["ran_s"] = round(sum(a - b for a, b in x["runs"]))
            x["starts"] = sum(a < DAY_S for a, _ in x["runs"])
        return out


def _log(rows: list[dict]) -> list[dict]:
    return [{k: r.get(k) for k in ("ts_utc", "doing", "target_c", "temp_c", "reason")} for r in reversed(rows[-40:])]


# ---------------------------------------------------------------------- points

def names(service: Service, of: str | None = None) -> list[str]:
    """What the equipment and sensors here are called, to find the documents about them. `of` is one channel or piece of equipment."""
    try:
        with service.open() as s:
            inv = service.edge(s).inventory
    except EdgeNotReady:
        return []
    here = [*((c.control_id, [c.label]) for c in inv.controls), *((x.switch_id, [x.label]) for x in inv.switches),
            *((u.unit_id, ["central air unit", u.label]) for u in inv.air_units), *((m.meter_id, [m.label]) for m in inv.meters), *((c.camera_id, [c.label]) for c in inv.cameras),
            *((m.microphone_id, [m.label]) for m in inv.microphones),
            *((c.channel_id, [d.model]) for d in inv.devices for c in d.channels)]
    return list(dict.fromkeys(name for id_, found in here if of in (None, id_) for name in found))


LIVE = ("channel_id", "quantity", "label", "unit", "decimals", "accuracy", "value", "state_label", "status", "reason", "flags", "certainty", "age_s", "hazard")


def live(service: Service) -> list[dict]:
    """The newest value of every sensor, room by room, as an instrument panel shows it. Cheap enough to ask for every few seconds."""
    with service.open() as s:
        running = service.edge(s).running
    now, rooms = service.state(), []
    for z in now["zones"]:
        here = [c for c in now["channels"] if c["zone_id"] == z["zone_id"] and not c.get("private") and c["quantity"] != "air_unit_point"]
        known = {c["quantity"]: c["value"] for c in here if running and c["value"] is not None and c["certainty"] != "unsure"}
        dew = dew_point_c(known["air_temperature"], known["relative_humidity"]) if {"air_temperature", "relative_humidity"} <= known.keys() else None
        rooms.append({"zone_label": z["label"], "dew_point": None if dew is None else round(dew, 1), "set_c": (now["climate"].get(z["zone_id"]) or {}).get("target_c"),
                      "sensors": [{k: c[k] for k in LIVE} | ({} if running else {"value": None, "state_label": None, "status": "silent"}) for c in here]})
    return [r for r in rooms if r["sensors"]]


def points(service: Service) -> list[dict]:
    """Every sensor, with how many of its readings of the last hour could be used, and what was wrong with the others."""
    rows = service.checkup()
    with service.open() as s:
        e, since = service.edge(s), service.clock.mono_ns() - HOUR_S * 10**9
        interval = {c.channel_id: d.interval_s for d in e.inventory.devices for c in d.channels}
        now = {c["channel_id"]: c for c in service.state()["channels"]}
        for r in rows:
            good, total, first = s.usable_counts(r["channel_id"], service.clock.boot_id, since)
            expected = max(1, round((service.clock.mono_ns() - first) / 1e9 / interval[r["channel_id"]])) if first else 0
            view = now[r["channel_id"]]
            r |= {k: view[k] for k in ("value", "unit", "decimals", "state_label", "quantity", "certainty", "wrong", "age_s")} | {"private": view.get("private", False)}
            r |= {"used": min(1.0, good / expected) if expected else None, "read": total,
                  "failed": s.flag_counts(r["channel_id"], service.clock.boot_id, since) if good < total else {}}
    return rows


# ---------------------------------------------------------------------- faults

def faults(home: Home) -> list[dict]:
    """Everything wrong in one home. One cause gives one fault: a board that is off does not list each of its sensors."""
    service, found, kinds = home.service, [], home.service.policy.faults
    board = home.boards.get(home.mode)

    def add(kind: str, where: str, since_s: float | None = None, *, detail: str | None = None,
            channel_id: str | None = None, zone: str | None = None, equipment_id: str | None = None) -> None:
        k = kinds[kind]
        advice = k.board if board and k.board else k
        found.append({"kind": kind, "level": k.level, "title": k.title, "means": k.means, "causes": advice.causes,
                      "steps": advice.steps, "where": where, "zone_label": zone, "since_s": round(since_s) if since_s is not None else None,
                      "detail": detail, "channel_id": channel_id, "equipment_id": equipment_id})

    with service.open() as s:
        try:
            e = service.edge(s)
        except EdgeNotReady:
            add("edge_stopped", "The whole home", detail="It has never been started.")
            return found
        if not e.running:
            add("edge_stopped", "The whole home", e.heartbeat_age_s)
            return found
        now, now_ns = datetime.fromisoformat(utc_now()), service.clock.mono_ns()
        channels, zones = service._channels(s, e), e.inventory.zones
        off = board is not None and time.monotonic() - board.heard >= BOARD_SILENT_S
        name = lambda c: service.policy.subject(c.channel.measurand, zones[c.zone_id].label)  # noqa: E731
        blind = [c for c in channels if c.channel.hazard and c.current is None]
        if off:
            add("board_silent", "All sensors of this home", time.monotonic() - board.heard if board.heard > 0 else None)
        quiet: set[str] = set()
        for c in channels:
            ch, zone = c.channel, zones[c.zone_id].label
            here = {"channel_id": ch.channel_id, "zone": zone}
            if ch.hazard and ch.burn_in_s > 0 and not s.burn_in_done(ch.channel_id):
                add("burn_in", name(c), **here)
            elif c in blind:
                add("gas_blind", name(c), c.age_s, detail=_sentence(c.reason), **here)
                continue
            newest = s.recent(ch.channel_id, service.clock.boot_id, 1)
            flags = [f.value for f in newest[0].flags] if newest else []
            fresh = bool(newest) and (now_ns - newest[0].mono_ns) / 1e9 <= ch.stale_after_s
            if not fresh or c.current is None and "READ_FAILED" in flags:
                device = e.inventory.device_of(ch.channel_id)
                if registry.on_a_network(device.driver):
                    error = newest[0].error if fresh else None
                    if error and what_it_said(error):
                        add("network_point", name(c), c.age_s, detail=_sentence(error), **here)
                    elif device.device_id not in quiet:          # one device, one fault, however many values it gives
                        quiet.add(device.device_id)
                        add("network_silent", device.model, c.age_s, detail=_sentence(error.split(": ", 1)[-1]) if error else None, **here)
                elif not off and not ch.hazard:
                    add("sensor_silent", name(c), c.age_s, detail=_sentence(c.reason), **here)
                continue
            for flag in flags:
                if flag in SEEN_AS and not (flag == "WARMING_UP" and ch.burn_in_s > 0):
                    add(SEEN_AS[flag], name(c), detail=s.flag_details(newest[0].id).get(flag), **here)
            if c.certainty == "unsure" and not {"STUCK", "DRIFT_CANDIDATE"} & set(flags):
                add("sensor_unsure", name(c), detail=f"{round(100 * c.wrong)}% chance that it is off by more than its accuracy." if c.wrong is not None else None, **here)
            if ch.calibration == "none" and s.calibration(ch.channel_id) is None:
                add("not_calibrated", name(c), **here)
        last = s.climate()
        for zone_id, x in service._climate(s, e).items():
            unit = e.inventory.control_of(zone_id).control_id
            zone, since = zones[zone_id].label, _seconds_ago(last[zone_id]["ts_utc"], now) if zone_id in last else None
            if x["doing"] == "failed":
                add("equipment_failed", f"{zone} {x['label']}", since, detail=x["reason"], zone=zone, equipment_id=unit)
            elif x["reason"] == NO_HELP:
                add("equipment_no_help", f"{zone} {x['label']}", since, zone=zone, equipment_id=unit)
        for c, doing, w in wear.weaker(service, s, e.inventory):
            add(wear.KIND, f"{zones[c.zone_id].label} {c.label}", zone=zones[c.zone_id].label, equipment_id=c.control_id, detail=wear.words(w, doing) + (" Its past is a recording." if wear.recorded(c) else ""))
        for zone_id, rows in service._switches(s, e).items():
            for x in rows:
                if x["doing"] == "failed":
                    add("equipment_failed", f"{zones[zone_id].label} {x['label']}", detail=x["reason"], zone=zones[zone_id].label, equipment_id=x["switch_id"])
        for u in e.inventory.air_units:
            if hits := air_units.broken(service, s, e.inventory, u):
                add(air_units.KIND, f"{zones[u.zone_id].label} {u.label}", -min(b.since for b in hits) * 60 / u.speed,
                    detail=air_units.words(service, hits[0], u), zone=zones[u.zone_id].label, equipment_id=u.unit_id)
        for m, x in meters.stay_on(service, s, e.inventory):
            add(meters.KIND, m.label, x["days"] * DAY_S, equipment_id=m.meter_id,
                detail=f"About {x['extra_w']:.0f} W more than usual never goes off, day and night. That is about {x['kwh_a_day']:g} kWh a day.")
        for kind, c, since, detail in cameras.found(service.cameras, home.home_id, e.inventory.cameras):
            add(kind, f"{zones[c.zone_id].label} {c.label}", _seconds_ago(since, now), zone=zones[c.zone_id].label, equipment_id=c.camera_id,
                detail=detail + (" This camera plays a recording." if c.recorded else ""))
        for kind, m, since, detail in sounds.found(service.sounds, home.home_id, e.inventory.microphones):
            add(kind, f"{zones[m.zone_id].label} {m.label}", _seconds_ago(since, now), zone=zones[m.zone_id].label, equipment_id=m.microphone_id,
                detail=detail + (" This is a recording." if m.recorded else ""))
        if not e.clock_ok:
            add("clock_wrong", "The device of this home")
        asked = [r for r in s.recent_responses(20) if r["is_fallback"] or r["provider"] != "template"][:10]
        failed = sum(bool(r["is_fallback"]) for r in asked)
        if len(asked) >= FAILS_OF and failed / len(asked) >= FAILS_FROM:
            add("model_failing", "Answers in this home", detail=f"{failed} of the last {len(asked)} answers.")
    return sorted(found, key=lambda f: f["level"])


def _sentence(text: str | None) -> str | None:
    return f"{text[0].upper()}{text[1:]}." if text else None


# -------------------------------------------------------------------------- AI

def ai(service: Service) -> dict:
    """How the last hundred answers of a home were made. No question and no answer is in here."""
    with service.open() as s:
        rows, worded = s.recent_responses(100), s.work_words()
    models = [r for r in rows if r["provider"] != "template" and not r["is_fallback"]]
    took = sorted(r["latency_ms"] for r in models)
    rules: dict[str, dict[str, int]] = {}
    shown = blocked = reworded = 0
    for r in rows:
        for d in r["gate"].decisions:
            shown += d.rendered is not None
            blocked += d.status == "reject"
            reworded += d.status == "accept_templated"
            if d.status != "accept" and d.rule:
                n = rules.setdefault(d.rule, {"reject": 0, "accept_templated": 0})
                n[d.status] += 1
    return {"models": [{"name": p.name, "hosted": p.hosted} for p in service.providers], "answers": len(rows),
            "by_model": len(models), "fallback": sum(bool(r["is_fallback"]) for r in rows),
            "first_try": sum(bool(r["first_pass_ok"]) for r in models), "unprompted": sum(r["asked_from"] == "event" for r in rows),
            "median_ms": statistics.median(took) if took else None, "slowest_ms": took[-1] if took else None,
            "shown": shown, "blocked": blocked, "reworded": reworded, "rules": dict(sorted(rules.items(), key=lambda x: int(x[0][1:]))),
            "worded": {"orders": len(worded), "by_model": sum(r["words"]["by_model"] for r in worded),
                       "median_ms": statistics.median(r["latency_ms"] for r in worded) if worded else None,
                       "stopped": [d for r in worded for d in r["words"]["decisions"] if d["rule"]][:20]}}


# ---------------------------------------------------------------------- system

def _home(h: Home) -> dict:
    service, board = h.service, h.boards.get(h.mode)
    out = {"edge": "never_started", "heartbeat_age_s": None, "clock_ok": None, "origin": None, "sensors": 0, "answering": 0,
           "failed_checks": 0, "readings": 0, "inventory": None, "auto": False, "gas": "unavailable", "settings": None}
    with h.base.open() as s:
        screens = s.monitors()
    out |= {"size_bytes": sum(os.path.getsize(p) for x in ("", "-wal") if os.path.exists(p := service.db + x)),
            "screens": [{"label": m["label"], "seen_utc": m["seen_utc"]} for m in screens],
            "board_age_s": None if board is None or board.heard < 0 else round(time.monotonic() - board.heard, 1)}
    with service.open() as s:
        try:
            e: Edge = service.edge(s)
        except EdgeNotReady:
            return out
        channels = service._channels(s, e)
        since = service.clock.mono_ns() - 60 * 10**9
        counts = [s.usable_counts(c.channel.channel_id, service.clock.boot_id, since) for c in channels]
        gas = [c for c in channels if c.channel.hazard]
        return out | {
            "edge": "running" if e.running else "silent", "heartbeat_age_s": e.heartbeat_age_s, "clock_ok": e.clock_ok,
            "origin": service._origin(channels), "sensors": len(channels), "session": e.session_id,
            "answering": sum(c.current is not None for c in channels) if e.running else 0,
            "readings": sum(n for _, n, _ in counts), "failed_checks": sum(n - good for good, n, _ in counts),
            "stored": s.newest_observation(), "inventory": s.edge_status()["inventory_hash"][:8], "auto": s.auto_since() is not None,
            "gas": "not_installed" if not gas else "watching" if e.running and all(c.current for c in gas) else "unavailable",
            "settings": {"outputs": [o.kind for o in e.inventory.outputs], "drivers": sorted({d.driver for d in e.inventory.devices}),
                         "emergency_number": e.inventory.emergency_number}}


def system(building: Building, boards: Boards | None, demo: bool) -> dict:
    policy = next(iter(building.homes.values())).service.policy
    c, archive = policy.rules.certainty, building.archive
    return {
        "homes": [{"home_id": h.home_id, "home": h.label, "mode": h.mode, **_home(h)} for h in building.homes.values()],
        "app": {"up_s": round(time.time() - STARTED), "python": platform.python_version(), "machine": f"{platform.system()} {platform.machine()}", "demo": demo},
        "history": None if archive is None else archive.answering,
        "boards": None if boards is None else {"connected": boards.connected, "server": boards.config.broker},
        "rules": {"fairly_from": c.fairly_from, "unsure_from": c.unsure_from, "auto_until": c.try_until},
    }


__all__ = ["ai", "equipment", "faults", "points", "runs", "system"]
