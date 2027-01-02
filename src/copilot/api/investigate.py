"""Looks into a fault by itself: a plan names the specialists, each reports what it finds, and the causes are ranked.

No language model takes part. Every finding is worked out from stored readings, logs and past repairs, and each one names
what it rests on. The specialists only read. What happens next is a work order that a person must approve (work.py).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import takewhile
from statistics import median

from copilot.contracts import (
    Finding, Flag, Investigation, InvestigationPlan, Observation, Quality, RankedCause, Specialist,
)
from copilot.evidence.pack import duration
from copilot.sensors import registry
from copilot.sensors.network import what_it_said
from copilot.store import ApiStore

from . import air_units, cameras, meters, sounds, wear
from .building import Building, Home
from .service import Edge
from .twin import beside, elsewhere

HOUR_S = 3600
BREAKS = 3                      # this often from good to bad in an hour: it comes and goes
JUMPS = 5
STEADY_READS = 10               # so many good readings in a row before it stopped
MOVED_C, HARDLY_C = 0.6, 0.3    # a room moved, a room hardly moved
AIR_POINTS = 5.0                # humidity that only outside air or water moves this fast
START_C = 1.0                   # runs begin in a clearly warmer or colder room than they used to
LIKELY, LEAD = 3, 2
TOLD = {"fault": "told_fault", "by_hand": "told_by_hand", "setup": "told_setup"}


@dataclass
class Case:
    building: Building
    home: Home
    fault: dict
    others: dict[str, list[dict]]        # home -> its faults, for the homes that run on the same kind of sensors
    repairs: list[dict]                  # finished work orders of this kind, newest first
    count: int                           # how often this fault came here in 7 days, this time included
    now: datetime
    s: ApiStore = None
    e: Edge = None
    findings: list[Finding] = field(default_factory=list)

    @property
    def service(self):
        return self.home.service


def _usable(o: Observation) -> bool:
    return o.value is not None and o.quality is not Quality.INVALID


def _rows(case: Case, channel_id: str, seconds: float) -> list[Observation]:
    """The last stretch, oldest first, failed reads included."""
    clock = case.service.clock
    newest = case.s.recent(channel_id, clock.boot_id, 1)
    return case.s.window(channel_id, clock.boot_id, clock.mono_ns() - int(seconds * 1e9), newest[0].origin) if newest else []


def _moved(rows: list[Observation]) -> float | None:
    """Middle value of the last fifth minus that of the first fifth."""
    values = [o.value for o in rows if _usable(o)]
    part = max(3, len(values) // 5)
    return median(values[-part:]) - median(values[:part]) if len(values) >= 2 * part else None


def _span(rows: list[Observation]) -> tuple[int, int] | None:
    return (rows[0].id, rows[-1].id) if rows else None


# ----------------------------------------------------------------- specialists

def _sensor(case: Case, say: Callable) -> None:
    inv, channel_id = case.e.inventory, case.fault["channel_id"]
    if channel_id is None:               # about equipment: look at the thermometer it works from
        control = next((c for c in inv.controls if c.control_id == case.fault["equipment_id"]), None)
        if control is None:
            return
        channel_id = control.channel_id
    about_equipment = case.fault["channel_id"] is None
    now = {c.channel.channel_id: c for c in case.service._channels(case.s, case.e)}
    rows = _rows(case, channel_id, HOUR_S)
    good = [_usable(o) for o in rows]
    here = {"channel_id": channel_id, "readings": _span(rows)}

    device = inv.device_of(channel_id)
    if registry.on_a_network(device.driver) and rows and rows[-1].error and (told := what_it_said(rows[-1].error)):
        say(TOLD[told], error=rows[-1].error, **here)
    if about_equipment:
        if {Flag.STUCK, Flag.DRIFT_CANDIDATE} & set(rows[-1].flags if rows else ()):
            say("sensor_flagged", **here)
    else:
        breaks = sum(a and not b for a, b in zip(good, good[1:]))
        if not any(good) and not case.s.ever_usable(channel_id, case.service.clock.boot_id):
            say("never_worked", **here)
        elif breaks >= BREAKS:
            say("comes_and_goes", n=breaks, **here)
        elif breaks <= 1 and rows and sum(good) >= STEADY_READS and now[channel_id].current is None:
            say("stopped_at_once", **here)
        jumps = sum(Flag.SPIKE in o.flags for o in rows)
        if jumps >= JUMPS:
            say("jumps_often", n=jumps, **here)
        siblings = beside(inv, channel_id)
        if siblings and now[channel_id].current is None:
            say("device_fine" if any(now[c.channel_id].current for c in siblings) else "device_silent", channel_id=siblings[0].channel_id)
    c = now[channel_id]
    if c.wrong is not None and c.wrong >= case.service.policy.rules.certainty.unsure_from:
        say("doubted", percent=round(100 * c.wrong), channel_id=channel_id)

    if c.channel.unit is None or c.channel.unit == "state" or not any(good):
        return
    _steady(case, say, channel_id, [o for o in rows if _usable(o)])
    if not about_equipment:              # the equipment specialist asks the other rooms its own question
        _rooms(case, say, channel_id)


def _steady(case: Case, say: Callable, channel_id: str, good: list[Observation]) -> None:
    """It repeats one value. Did the other value of the same sensor change meanwhile?"""
    same = list(takewhile(lambda o: o.value == good[-1].value, reversed(good)))
    if len(same) < STEADY_READS:
        return
    for other in beside(case.e.inventory, channel_id):
        values = [o.value for o in _rows(case, other.channel_id, HOUR_S) if _usable(o) and o.mono_ns >= same[-1].mono_ns]
        if len(values) < STEADY_READS:
            continue
        if max(values) - min(values) > 2 * other.resolution:
            say("same_value", value=f"{same[0].value:g}", time=duration((same[0].mono_ns - same[-1].mono_ns) / 1e9),
                channel_id=channel_id, readings=(same[-1].id, same[0].id))
        else:
            say("room_steady", channel_id=other.channel_id)
        return


def _others(case: Case, channel_id: str, seconds: float) -> dict[str, float]:
    """Room -> how far the same quantity moved there."""
    moved = {case.e.inventory.zones[z].label: _moved(_rows(case, c.channel_id, seconds)) for z, c in elsewhere(case.e.inventory, channel_id)}
    return {label: m for label, m in moved.items() if m is not None}


def _rooms(case: Case, say: Callable, channel_id: str, seconds: float = 900) -> None:
    """Did most other rooms move the same way? Then the sensor is probably right."""
    own, others = _moved(_rows(case, channel_id, seconds)), _others(case, channel_id, seconds)
    unit = next(c.unit for c in case.e.inventory.channels if c.channel_id == channel_id)
    if own is None or not others or abs(own) < (MOVED_C if unit == "degC" else AIR_POINTS):
        return
    same = [label for label, m in others.items() if m * own > 0 and abs(m) >= abs(own) / 2]
    if 2 * len(same) >= len(others):
        say("rooms_agree", names=", ".join(same), channel_id=channel_id)
    else:
        say("rooms_differ", channel_id=channel_id)


def _equipment(case: Case, say: Callable) -> None:
    inv = case.e.inventory
    control = next((c for c in inv.controls if c.control_id == case.fault["equipment_id"]), None)
    if control is None:
        return
    since = (case.now - timedelta(days=1)).isoformat(timespec="milliseconds")
    runs, running = [], None             # (what it did, seconds ago it began, seconds ago it ended)
    for r in case.s.equipment_log("climate_log", control.zone_id, since):
        ago = max(0.0, (case.now - datetime.fromisoformat(r["ts_utc"])).total_seconds())
        if running and r["doing"] != running[0]:
            runs.append((*running, ago))
            running = None
        if running is None and r["doing"] in ("cooling", "heating"):
            running = (r["doing"], ago)
    if running:
        runs.append((*running, 0.0))
    if not runs:
        return

    def change(run) -> tuple[float | None, list[Observation]]:
        doing, began, ended = run
        end_ns = case.service.clock.mono_ns() - int(ended * 1e9)
        rows = [o for o in _rows(case, control.channel_id, began) if o.mono_ns <= end_ns]
        moved = _moved(rows)
        return (None if moved is None else moved if doing == "heating" else -moved), rows      # above 0: the right way

    doing, began, _ = runs[-1]
    helped, rows = change(runs[-1])
    minutes = round(began / 60)
    if case.fault["kind"] == "equipment_no_help" and helped is not None:
        shown = f"{helped if doing == 'heating' else -helped:+.1f}"
        sign = "wrong_way" if helped <= -MOVED_C else "too_little" if helped > HARDLY_C else "flat"
        say(sign, change=shown, minutes=minutes, channel_id=control.channel_id, readings=_span(rows))
        _air(case, say, control.zone_id, began)
        against = 1 if doing == "cooling" else -1
        others = _others(case, control.channel_id, began)
        if others and 2 * len(names := [label for label, m in others.items() if m * against >= MOVED_C]) >= len(others):
            say("load_everywhere", way="warmer" if against > 0 else "colder", names=", ".join(names), channel_id=control.channel_id)
    if any((change(r)[0] or 0) >= MOVED_C for r in runs[:-1]):
        say("worked_before", channel_id=control.channel_id)


def _air(case: Case, say: Callable, zone_id: str, seconds: float) -> None:
    """Outside air changes the humidity of one room. A shower somewhere else must not hide that."""
    humidity = next((c for d in case.e.inventory.devices if d.zone_id == zone_id for c in d.channels if c.measurand == "relative_humidity"), None)
    own = _moved(_rows(case, humidity.channel_id, seconds)) if humidity else None
    if own is None:
        return
    others = _others(case, humidity.channel_id, seconds).values()
    if abs(own) < AIR_POINTS / 2:
        say("air_steady", channel_id=humidity.channel_id)
    elif abs(own) >= AIR_POINTS and 2 * sum(m * own > 0 and abs(m) >= abs(own) / 2 for m in others) < max(1, len(others)):
        say("air_changed", change=f"{own:+.0f}", channel_id=humidity.channel_id)


def _air_unit(case: Case, say: Callable) -> None:
    """A central unit: each rule that was broken is a finding, with the readings of the point behind the coils."""
    unit = case.e.inventory.air_unit(case.fault["equipment_id"])
    if unit is None:
        return
    channel_id, clock = unit.points["supply"], case.service.clock
    rows = _rows(case, channel_id, air_units.DAY_MIN * 60 / unit.speed)
    for b in air_units.broken(case.service, case.s, case.e.inventory, unit):
        at = lambda o: (o.mono_ns - clock.mono_ns()) / 60e9 * unit.speed  # noqa: E731
        case.findings.append(Finding(by="air", sign=b.sign, text=air_units.words(case.service, b, unit), channel_id=channel_id,
                                     readings=_span([o for o in rows if b.since <= at(o) <= b.until])))


def _power(case: Case, say: Callable) -> None:
    """Something never goes off: did it begin at once, and did the rest of the day change too?"""
    meter = next((m for m in case.e.inventory.meters if m.meter_id == case.fault["equipment_id"]), None)
    told = meters.story(meters.Use(case.service, case.s, meter)) if meter else None
    if told is None:
        return
    extra, here = told["extra"], {"channel_id": meter.channel_id}
    say("power_at_once" if told["at_once"] else "power_grew", day=f"{told['began']:%d %B}".lstrip("0"), watts=f"{extra['extra_w']:.0f}", **here)
    if (rest := told["rest_kwh"]) is not None:
        more = rest > max(2.0, 12 * extra["extra_w"] / 1000)
        say("power_day_too" if more else "power_only", kwh=f"{rest:.0f}", **here)


def _wear(case: Case, say: Callable) -> None:
    """Weaker than it was: at once or little by little, from a hotter room, and only this one?"""
    control = next((c for c in case.e.inventory.controls if c.control_id == case.fault["equipment_id"]), None)
    hit = next(((doing, w) for c, doing, w in wear.weaker(case.service, case.s, case.e.inventory) if c is control), None)
    if hit is None:
        return
    doing, w = hit
    if wear.recorded(control):
        say("strength_recorded")
    if w.before_lost is not None:
        say("weaker_at_once" if w.before_lost < 0.1 else "weaker_slowly", now=f"{100 * w.lost:.0f}", before=f"{max(0.0, 100 * w.before_lost):.0f}")
    apart = w.now_start_c - w.usual_start_c if doing == "cooling" else w.usual_start_c - w.now_start_c
    if apart >= START_C:
        say("starts_harder", now=f"{w.now_start_c:.1f}", usual=f"{w.usual_start_c:.1f}")
    elif apart <= -START_C:
        say("starts_easier", now=f"{w.now_start_c:.1f}", usual=f"{w.usual_start_c:.1f}")
    others = wear.others(case.building, case.service, control.control_id, doing)
    if others:
        weaker = [name for name, x in others if x.lost >= case.service.policy.rules.wear.weaker / 2]
        say("weaker_too", names=", ".join(weaker)) if 2 * len(weaker) >= len(others) else say("others_strong")


def _camera(case: Case, say: Callable) -> None:
    """What the camera itself can tell. The picture model may only add a word from its list."""
    c = next((c for c in case.e.inventory.cameras if c.camera_id == case.fault["equipment_id"]), None)
    keeper = case.service.cameras
    w = keeper.watches.get((case.home.home_id, c.camera_id)) if keeper and c else None
    if w is None:
        return
    if c.recorded:
        say("view_recorded")
    if case.fault["kind"] == cameras.BLIND:
        signs = {"covered": "lens_covered", "blurred": "lens_blurred", "other_view": "view_elsewhere", "frozen": "picture_frozen", "silent": "camera_silent"}
        if w.sight in signs:
            say(signs[w.sight])
        return
    here = keeper.changes(case.home.home_id, c.camera_id, "open")
    if not here:
        return
    named = here[0]
    if named["thing"]:
        say("looks_new" if named["way"] == "new" else "looks_gone", thing=keeper.rules.things[named["thing"]].label)
    else:
        say("not_named")
    say("one_place") if len(here) == 1 else say("many_places", n=len(here))


def _sound(case: Case, say: Callable) -> None:
    """How the sound of a machine differs. It can hint at a part, and never tells which one it is."""
    m = next((m for m in case.e.inventory.microphones if m.microphone_id == case.fault["equipment_id"]), None)
    keeper = case.service.sounds
    x = keeper.listeners.get((case.home.home_id, m.microphone_id)) if keeper and m else None
    if x is None:
        return
    if m.recorded:
        say("sound_recorded")
    if case.fault["kind"] == sounds.DEAF:
        signs = {"nothing": "hears_nothing", "too_loud": "hears_too_much", "gone": "microphone_silent"}
        if x.hearing in signs:
            say(signs[x.hearing])
        return
    here = keeper.changes(case.home.home_id, m.microphone_id, "open")
    if not here:
        return
    c, rule = here[0]["found"], keeper.rule
    if c.louder_db <= -rule.stopped:
        say("sound_stopped", db=f"{-c.louder_db:.0f}")
    elif c.louder_db >= rule.louder:
        say("sound_louder", db=f"{c.louder_db:.0f}")
    elif c.louder_db <= -rule.louder:
        say("sound_quieter", db=f"{-c.louder_db:.0f}")
    if c.louder_db > -rule.stopped and c.where_db >= sounds.MOVED_DB and c.where != "middle":
        say("sound_high" if c.where == "high" else "sound_low")
    if c.tone_hz:
        say("sound_tone", hz=f"{float(f'{c.tone_hz:.2g}'):.0f}")
    others = [o for key, o in list(keeper.listeners.items()) if o is not x and key[0] == case.home.home_id and o.config.zone_id == m.zone_id and o.usual]
    if others:
        too = [o.config.label for o in others if o.open_id is not None]
        say("sounds_too", names=", ".join(too)) if too else say("sounds_alone")


def _building(case: Case, say: Callable) -> None:
    kind = case.fault["kind"]
    same = [h for h, faults in case.others.items() if any(f["kind"] == kind for f in faults)]
    if same:
        say("many_homes", names=", ".join(same))
    elif case.others:
        say("one_home")
    if case.e is None or not case.e.running:
        return
    inv = case.e.inventory
    own = inv.device_of(case.fault["channel_id"]).device_id if case.fault["channel_id"] else None
    now = {c.channel.channel_id: c for c in case.service._channels(case.s, case.e)}
    silent = [d for d in inv.devices if d.device_id != own and not any(now[c.channel_id].current for c in d.channels)]
    if silent:
        say("others_silent", names=", ".join(sorted({inv.zones[d.zone_id].label for d in silent})))
    elif len(inv.devices) > 1:
        say("others_fine")


def _memory(case: Case, say: Callable) -> None:
    if case.count > 1:
        say("comes_back", n=case.count)


SPECIALISTS: dict[Specialist, Callable] = {"sensor": _sensor, "equipment": _equipment, "air": _air_unit, "power": _power, "wear": _wear, "camera": _camera, "sound": _sound, "building": _building, "memory": _memory}


# ----------------------------------------------------------------- coordinator

def investigate(case: Case) -> Investigation | None:
    """None for a fault whose cause is known already, such as a missing calibration."""
    config = case.service.policy.causes
    plan = config.faults.get(case.fault["kind"])
    if plan is None:
        return None
    with case.service.open() as case.s:
        row = case.s.edge_status()
        case.e = case.service.edge(case.s) if row is not None else None
        for name in plan.ask:
            if case.e is None and name in ("sensor", "equipment", "air", "power", "wear", "camera", "sound"):
                continue

            def say(sign: str, *, channel_id: str | None = None, readings=None, by=name, **seen) -> None:
                case.findings.append(Finding(by=by, sign=sign, text=config.findings[sign].format(**seen),
                                             channel_id=channel_id, readings=readings))
            SPECIALISTS[name](case, say)
    return rank(plan, case.findings, _learned(case, plan), config.findings)


def _learned(case: Case, plan: InvestigationPlan) -> dict[str, tuple[int, str]]:
    """What repairs here taught us: a cause that was right before gains, and one whose repair just failed loses."""
    out: dict[str, tuple[int, str]] = {}
    text = case.service.policy.causes.findings
    for cause in plan.causes:
        right = sum(r["result"] == "fixed" and r["cause_found"] == cause for r in case.repairs)
        if right:
            out[cause] = min(2, right), text["was_cause"].format(n=right)
    here = next((r for r in case.repairs if r["same_place"]), None)
    if here and here["result"] == "still_there" and here["cause_found"] in plan.causes:
        out[here["cause_found"]] = -4, text["did_not_help"]
    return out


def rank(plan: InvestigationPlan, findings: list[Finding], learned: dict[str, tuple[int, str]], words: dict[str, str]) -> Investigation:
    signs, ranked = {f.sign for f in findings}, []
    for name, c in plan.causes.items():
        points = sum(p for sign, p in c.signs.items() if sign in signs)
        if name in learned and "memory" in plan.ask:
            points += learned[name][0]
            findings = [*findings, Finding(by="memory", sign="did_not_help" if learned[name][0] < 0 else "was_cause", text=f"{c.label}: {learned[name][1]}")]
        ranked.append(RankedCause(cause=name, label=c.label, points=points, do=c.do))
    ranked.sort(key=lambda r: -r.points)            # equal points stay in the order of the file
    lead = ranked[0].points - ranked[1].points
    verdict = "likely" if ranked[0].points >= LIKELY and lead >= LEAD else "possible" if ranked[0].points > 0 and lead > 0 else "open"
    return Investigation(verdict=verdict, findings=findings, causes=ranked, asked=plan.ask)


__all__ = ["Case", "investigate", "rank"]
