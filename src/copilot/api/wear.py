"""Does equipment get weaker over the months? Keeps how far a room moved in each good start, and compares. It only reads.

A run counts when the log of the edge process shows an hour of rest and then half an hour of work without a break, in one
session, and the thermometer gave good readings at both ends. Only the date of a run is kept. The list is about the equipment
and not about people, so it stays when a new tenant moves in.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from itertools import groupby

from copilot.contracts import ControlConfig, Flag, Inventory, Observation, Origin, Quality
from copilot.controls.sim import recorded_starts
from copilot.quality.wear import Start, Wear, judge, measure
from copilot.store import ApiStore

from .service import EdgeNotReady, Service

KIND = "equipment_weaker"
CATCH_UP = timedelta(hours=48)     # runs that are worked out after a break
RESTS = ("idle", "off")            # while it is "held" for gas, or does not answer, it may still run
NOW_WORDS = {"cooling": "cools", "heating": "warms"}


def recorded(control: ControlConfig) -> bool:
    """Its past comes from a file and not from equipment here. Every screen says so."""
    return control.driver == "sim" and "past_starts" in control.options


def _today(service: Service) -> date:
    return datetime.fromisoformat(service.clock.utc()).astimezone().date()


def update(service: Service, s: ApiStore, inv: Inventory) -> None:
    """Writes the good starts that are not stored yet."""
    clock, rule = service.clock, service.policy.rules.wear
    if not inv.controls or not clock.synced():
        return
    now, now_ns = datetime.fromisoformat(clock.utc()), clock.mono_ns()
    for c in inv.controls:
        have, rows = {x["run"] for x in s.equipment_starts(c.control_id)}, []
        if recorded(c) and not have:
            past = recorded_starts(c.options["past_starts"])
            rows = [(c.control_id, n - len(past), "cooling", (_today(service) - timedelta(days=ago)).isoformat(), start, moved, Origin.REPLAY.value)
                    for n, (ago, start, moved) in enumerate(past)]
        for run, doing, began in _good_runs(s.equipment_log("climate_log", c.zone_id, (now - CATCH_UP).isoformat(timespec="milliseconds")), now, rule):
            if run in have:
                continue
            at = lambda minutes: now_ns - int(((now - began).total_seconds() - 60 * minutes) * 1e9)  # noqa: B023, E731
            newest = s.recent(c.channel_id, clock.boot_id, 1)
            if not newest:
                continue
            around = lambda a, b: [o.value for o in s.window(c.channel_id, clock.boot_id, at(a), newest[0].origin, at(b)) if _good(o)]  # noqa: B023, E731
            if found := measure(around(-rule.around_min, 0), around(rule.run_min - rule.around_min, rule.run_min), doing == "heating"):
                rows.append((c.control_id, run, doing, began.astimezone().date().isoformat(), round(found[0], 2), round(found[1], 2), newest[0].origin.value))
        if rows:
            s.add_equipment_starts(rows)


def _good(o: Observation) -> bool:
    return o.value is not None and o.quality is not Quality.INVALID and not {Flag.STUCK, Flag.DRIFT_CANDIDATE} & set(o.flags)


def _good_runs(log: list[dict], now: datetime, rule) -> list[tuple[int, str, datetime]]:
    """(row in the log, what it did, when it began) of each run that counts. Nothing is known about the time between two sessions."""
    out = []
    for _, rows in groupby(log, key=lambda r: r["session_id"]):
        spans = [(what, list(part)) for what, part in groupby(rows, key=lambda r: "rest" if r["doing"] in RESTS else r["doing"])]
        times = [datetime.fromisoformat(part[0]["ts_utc"]) for _, part in spans]
        for n in range(1, len(spans)):
            what, began = spans[n][0], times[n]
            # The last span of an earlier session ended at a moment that nobody knows.
            ended = times[n + 1] if n + 1 < len(spans) else now if spans[n][1][-1] is log[-1] else None
            if (what in NOW_WORDS and spans[n - 1][0] == "rest" and began - times[n - 1] >= timedelta(minutes=rule.rest_min)
                    and ended is not None and ended - began >= timedelta(minutes=rule.run_min)):
                out.append((spans[n][1][0]["id"], what, began))
    return out


def _worked_on(s: ApiStore, control_id: str) -> tuple[int | None, int | None]:
    """The day of the last repair that is known to have ended this fault, and of the last one at all."""
    done = [o for o in s.work_orders() if o["kind"] == KIND and o["equipment_id"] == control_id and o["state"] == "done"]
    when = lambda o: next(x["ts_utc"] for x in reversed(o["log"]) if x["by_"] == "staff")  # noqa: E731
    day = lambda o: datetime.fromisoformat(when(o)).astimezone().date().toordinal()  # noqa: E731
    return next((day(o) for o in done if o["result"] == "fixed"), None), day(done[0]) if done else None


def condition(service: Service, s: ApiStore, inv: Inventory, control: ControlConfig) -> dict[str, Wear]:
    """cooling, heating -> how strong it is now. Readings of different kinds are never mixed."""
    rows, today = s.equipment_starts(control.control_id), _today(service).toordinal()
    if not rows:
        return {}
    kind = Origin.REPLAY.value if recorded(control) else rows[-1]["origin"]
    fixed, touched = _worked_on(s, control.control_id)
    # A thermometer in whole degrees cannot show that a quarter of 3 degrees is missing.
    rule = service.policy.rules.wear
    rule = rule.model_copy(update={"least_c": max(rule.least_c, inv.channel(control.channel_id).resolution / rule.weaker)})
    starts: dict[str, list[Start]] = {}
    for r in rows:
        if r["origin"] == kind:
            starts.setdefault(r["doing"], []).append(Start(date.fromisoformat(r["day"]).toordinal(), r["start_c"], r["moved_c"]))
    return {doing: judge(x, today, rule, fixed, touched) for doing, x in starts.items()}


def weaker(service: Service, s: ApiStore, inv: Inventory) -> list[tuple[ControlConfig, str, Wear]]:
    """For the list of faults. One entry for each control, about what it lost most in."""
    out = []
    for c in inv.controls:
        lost = [(w.lost, doing, w) for doing, w in condition(service, s, inv, c).items() if w.state == "weaker"]
        if lost:
            _, doing, w = max(lost, key=lambda x: x[0])
            out.append((c, doing, w))
    return out


def words(w: Wear, doing: str) -> str:
    return f"It {NOW_WORDS[doing]} {100 * w.lost:.0f}% less than usual: {w.now_c:.1f} °C in the first half hour, usually {w.usual_c:.1f} °C."


def view(service: Service, s: ApiStore, inv: Inventory, control: ControlConfig) -> dict:
    """For the page Equipment."""
    rule, rows = service.policy.rules.wear, s.equipment_starts(control.control_id)
    out = {"needs": rule.learn_starts, "note": control.options.get("note") if recorded(control) else None, "states": [], "months": []}
    for doing, w in condition(service, s, inv, control).items():
        out["states"].append({"doing": doing, "state": w.state, "learned": w.learned, "usual_c": w.usual_c, "now_c": w.now_c, "lost": w.lost})
        by_month = groupby((r for r in rows if r["doing"] == doing), key=lambda r: r["day"][:7])
        for month, part in by_month:
            moved = sorted(r["moved_c"] for r in part)
            out["months"].append({"doing": doing, "month": month, "starts": len(moved), "moved_c": moved[len(moved) // 2]})
    return out


def others(building, service: Service, control_id: str, doing: str) -> list[tuple[str, Wear]]:
    """How the other equipment of the building fares, by name. Simulated and real homes are never compared."""
    out = []
    for home in building.homes.values():
        if home.service.simulated() != service.simulated():
            continue
        try:
            with home.service.open() as s:
                inv = home.service.edge(s).inventory
                for c in inv.controls:
                    w = None if home.service is service and c.control_id == control_id else condition(home.service, s, inv, c).get(doing)
                    if w and w.lost is not None:
                        out.append((f"{home.label}, {inv.zones[c.zone_id].label.lower()}", w))
        except EdgeNotReady:
            continue
    return out


def watched_long_enough(service: Service, s: ApiStore, inv: Inventory, control_id: str) -> bool:
    """After a repair: enough good starts on the days after it. Before that nothing can be said."""
    control = next((c for c in inv.controls if c.control_id == control_id), None)
    return control is not None and any(w.state in ("same", "weaker") for w in condition(service, s, inv, control).values())


def keep(service: Service) -> None:
    """Called now and then, so that no run is lost while nobody looks at the page."""
    try:
        with service.open() as s:
            update(service, s, service.edge(s).inventory)
    except EdgeNotReady:
        pass


__all__ = ["KIND", "condition", "keep", "others", "recorded", "view", "watched_long_enough", "weaker", "words"]
