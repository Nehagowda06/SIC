"""Builds the evidence pack: everything one answer may rest on, and nothing else."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from copilot.contracts import (
    Certainty, CertaintyRule, ChannelConfig, EvidenceItem, EvidencePack, Flag, Inventory, Observation,
    Origin, Profile, Quality,
)
from copilot.policy import Policy
from copilot.policy.certainty import certainty_of
from copilot.policy.climate import dew_point_c, heat_index_c
from copilot.policy.conditions import active_conditions
from copilot.policy.hazard import MOULD, cold_text, heat_text, in_case_text, no_help_text
from copilot.policy.needs import NO_HELP
from copilot.policy.text import has_any, normalise, unit_label
from copilot.store import ApiStore

from . import derive
from .manuals import Manuals, Quote
from .router import OUR_LIMITS, Route, route

DEGRADED_CAVEATS = {
    Flag.STUCK: "The sensor has repeated the same value for a while and may be stuck.",
    Flag.DRIFT_CANDIDATE: "Readings have shifted slowly from their starting level. That may be the room or the sensor.",
    Flag.UNCALIBRATED: "This sensor is not calibrated, so only compare it with itself.",
    Flag.CLOCK_UNSYNCED: "The clock is not set, so times may be wrong.",
}
INVALID_REASONS = {
    Flag.WARMING_UP: "the sensor is warming up",
    Flag.READ_FAILED: "the sensor is not answering",
    Flag.OUT_OF_RANGE: "the readings are outside what the sensor can measure",
    Flag.SPIKE: "the latest readings jump too much to trust",
}


CLIMATE = {"air_temperature", "relative_humidity", "dew_point", "heat_index", "set_temperature", "co2"}
CLOSEST = 0.15               # below this the nearest page of a manual is not worth naming
DOUBT_KEEPS_S = 180          # judged about once a minute, and again when the value moves


@dataclass
class ChannelNow:
    """The state of one channel at the moment of asking."""

    channel: ChannelConfig
    zone_id: str
    status: str                          # valid, degraded, invalid, stale, missing
    current: Observation | None = None   # usable and fresh
    last_good: Observation | None = None
    age_s: float | None = None           # of `current`, else of `last_good`
    reason: str | None = None
    origin: Origin | None = None
    certainty: Certainty | None = None   # how sure our own network is (quality/doubt.py)
    low: float | None = None
    high: float | None = None
    wrong: float | None = None


def duration(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.0f} h"


def part_of_day(ts_utc: str, clock_ok: bool) -> str | None:
    """In local time. None when the clock is not set, because a guess would be worse."""
    if not clock_ok or ts_utc < "2020":
        return None
    hour = datetime.fromisoformat(ts_utc).astimezone().hour
    return "night" if hour < 5 or hour >= 22 else "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"


def before(pack: EvidencePack) -> Route:
    """What an earlier question was about, for one that follows on from it."""
    known = {i.quantity for i in pack.items if i.kind != "unavailable"} | {i.quantity for i in pack.items if i.channel_ids}
    about = [q for q in pack.about if q not in OUR_LIMITS]
    return Route(quantities=[q for q in about if q in known], abstain_on=[q for q in about if q not in known],
                 zones=pack.about_zones, zone_named=len(pack.about_zones) == 1, general=not about,
                 wants_trend=any(i.metric == "trend" for i in pack.items))


def channel_now(store, channel: ChannelConfig, zone_id: str, boot_id: str, now_ns: int,
                rule: CertaintyRule) -> ChannelNow:
    """STALE and MISSING are worked out here. They are never stored on a reading."""
    rows = store.recent(channel.channel_id, boot_id, limit=1)
    if rows and rows[0].quality == Quality.INVALID:         # rarely needed, and 30 times the work
        rows = store.recent(channel.channel_id, boot_id)
    if not rows:
        return ChannelNow(channel, zone_id, "missing", reason="there are no readings since the system started")
    newest = rows[0]
    good = next((o for o in rows if o.quality != Quality.INVALID), None)
    age = max(0.0, (now_ns - good.mono_ns) / 1e9) if good else None      # it can arrive while we are looking
    state = ChannelNow(channel, zone_id, "valid", last_good=good, age_s=age, origin=newest.origin)
    if good and age <= channel.stale_after_s:
        state.current = good
        state.status = good.quality.value
        d = store.doubt(channel.channel_id, boot_id) if not channel.hazard and channel.accuracy else None
        if d and now_ns - d["mono_ns"] < DOUBT_KEEPS_S * 1e9:
            state.low, state.high, state.wrong = min(d["low"], good.value), max(d["high"], good.value), d["wrong"]
            state.certainty = certainty_of(d["low"], d["high"], d["wrong"], channel.accuracy, channel.resolution, rule, good.flags)
        return state
    newest_age = (now_ns - newest.mono_ns) / 1e9
    if newest_age > channel.stale_after_s:
        state.status, state.reason = "stale", f"the last reading was {duration(newest_age)} ago"
    else:
        state.status = "invalid"
        state.reason = next(text for flag, text in INVALID_REASONS.items() if flag in newest.flags)
    return state


def zone_values(channels: list[ChannelNow], zone_id: str, doubted: bool = False) -> dict[str, float]:
    """What may be judged as too warm, too damp and so on. A reading we are not sure about is left out, unless `doubted`."""
    values: dict[str, float] = {}
    for c in channels:
        if c.zone_id == zone_id and c.current is not None and (doubted or c.certainty != "unsure"):
            values.setdefault(c.channel.measurand, c.current.value)
    return values


class PackBuilder:
    def __init__(self, store: ApiStore, inventory: Inventory, policy: Policy, profile: Profile, *,
                 boot_id: str, now_ns: int, now_utc: str, clock_ok: bool):
        self.store, self.inv, self.policy, self.profile = store, inventory, policy, profile
        self.boot_id, self.now_ns, self.now_utc, self.clock_ok = boot_id, now_ns, now_utc, clock_ok
        self.lex = policy.lexicon
        self.equipment = list(dict.fromkeys([*profile.equipment, *inventory.equipment]))    # listed, or connected here
        self.items: list[EvidenceItem] = []
        self._derived_rows: list[dict] = []

    # ------------------------------------------------------------------ helpers

    def _add(self, **kw) -> EvidenceItem:
        zone = kw.get("zone_id")
        kw.setdefault("zone_label", self.inv.zones[zone].label if zone else None)
        kw.setdefault("label", self._label(kw.get("quantity"), kw["zone_label"]))
        item = EvidenceItem(handle=f"E{len(self.items) + 1}", **kw)
        self.items.append(item)
        return item

    def _label(self, quantity: str | None, zone_label: str | None) -> str:
        name = self.policy.quantity_label(quantity) if quantity else "Evidence"
        return f"{name}, {zone_label}" if zone_label else name

    def _caveats(self, quantity: str, flags) -> list[str]:
        note = self.lex.quantities[quantity].note
        return ([note] if note else []) + [t for f, t in DEGRADED_CAVEATS.items() if f in flags]

    def _record(self, metric: str, channel_ids: list[str], value: float, first: int, last: int,
                used: int, excluded: int, window_s: int | None = None) -> None:
        self._derived_rows.append(dict(
            metric=metric, function_version=derive.FUNCTION_VERSION, channel_ids=json.dumps(channel_ids),
            window_s=window_s, n_used=used, n_excluded=excluded, obs_first=first, obs_last=last,
            value=value, ts_utc=self.now_utc))

    # -------------------------------------------------------------------- build

    def build(self, question: str, *, trigger: str = "user", focus: Route | None = None,
              photo: str | None = None, earlier: EvidencePack | None = None,
              manuals: Manuals | None = None, tenant: bool = False, recent_gas: bool = False) -> EvidencePack:
        """`photo` is "attached", or "unseen" when no connected model can look at it.

        `earlier` is the pack of the question before this one on the same screen.
        `tenant`: somebody in the home asks. Then gas comes first, whatever the question was. Staff still get readings.
        `recent_gas`: a gas alert ended, or somebody reported a smell, a short while ago.
        """
        r = focus or route(question, self.inv, self.lex, before(earlier) if earlier else None,
                           photo=photo is not None)
        quote = self._look_up(question, r, manuals) if manuals and trigger == "user" and photo is None else None
        self._settings, self._targets = self.store.climate(), self.store.targets()
        channels = [
            channel_now(self.store, c, d.zone_id, self.boot_id, self.now_ns, self.policy.rules.certainty)
            for d in self.inv.devices if d.zone_id in r.zones for c in d.channels
        ]

        conditions: dict[str, list[str]] = {}   # zone -> active condition ids
        for z in r.zones:
            values = zone_values(channels, z)
            t, h = values.get("air_temperature"), values.get("relative_humidity")
            if t is not None and h is not None:
                values["heat_index"] = heat_index_c(t, h)
            conditions[z] = active_conditions(self.policy.rules, values, self.profile)
        # A reading we are not sure about never supports advice, but it can still speak against some.
        perhaps = {cid for z in r.zones for cid in active_conditions(self.policy.rules, zone_values(channels, z, doubted=True), self.profile)}

        for rid in r.reports:
            report = self.lex.occupant_reports[rid]
            self._add(kind="occupant_report", label="What you told us", text=report.label)

        if photo == "attached":
            self._add(kind="visual", label="Your photo")
        elif photo == "unseen":
            r.abstain_on.append("photo_contents")

        for z in r.zones:
            self._zone(z, r, [c for c in channels if c.zone_id == z], conditions[z])
        for q in r.abstain_on:
            self._not_measurable(q, r)

        if quote:
            self._add(kind="document", label=quote.title, text=quote.text, document_id=quote.manual_id, page=quote.page, more_pages=quote.more,
                      caveats=[*([f"Page{'s' if len(quote.more) > 1 else ''} {' and '.join(map(str, quote.more))} may help too."] if quote.more else []),
                               f"If you need help now, call {self.inv.emergency_number}."])

        known = set.intersection(*(set(zone_values(channels, z, doubted=True)) for z in r.zones)) if r.zones else set()
        reasons = self._actions(r, conditions, perhaps, known)
        if reasons or r.general or "comfort_rating" in r.abstain_on:
            self._profile_item()

        alerts = self.store.open_alerts()
        urgent = {self.lex.occupant_reports[x].urgent for x in r.reports}
        fire, unwell, fuel = "fire" in urgent, "unwell" in urgent, "fuel" in urgent
        smell = fire or "gas" in urgent
        gas = any(a.kind == "GAS_RESPONSE_ELEVATED" and a.state == "active" for a in alerts)
        # Somebody who only asks how warm a room is gets that, a while after an alert. Anything else could be "is it over?"
        about_climate = bool(r.quantities) and not r.general and not r.abstain_on and set(r.quantities) <= CLIMATE
        gas_first = None if not tenant or smell or unwell else "now" if gas else "not_over" if recent_gas and not about_climate else None
        # An answer with no reading in it still comes from a real or a simulated home.
        origins = {c.origin for c in channels or [
            channel_now(self.store, c, d.zone_id, self.boot_id, self.now_ns, self.policy.rules.certainty) for d in self.inv.devices for c in d.channels]
            if c.origin}
        if self._derived_rows:
            self.store.add_derived(self._derived_rows)
        return EvidencePack(
            question=question, trigger=trigger, created_utc=self.now_utc, clock_ok=self.clock_ok,
            earlier_question=earlier.question if earlier and r.follows else None,
            part_of_day=part_of_day(self.now_utc, self.clock_ok),
            about=[] if r.general else [*r.quantities, *r.abstain_on], about_zones=r.zones,
            # If any row was simulated or replayed, the whole answer is labelled that way.
            origin=next((o for o in (Origin.SIM, Origin.REPLAY, Origin.LIVE) if o in origins), None),
            items=self.items,
            must_abstain_on=r.abstain_on,
            allowed_actions=[] if gas or smell or unwell or fuel or recent_gas else list(reasons),
            action_reasons={} if gas or smell or unwell or fuel or recent_gas else reasons,
            active_conditions=sorted({c for ids in conditions.values() for c in ids}),
            gas_alert_active=gas, smell_reported=smell, fire_reported=fire, unwell_reported=unwell, fuel_reported=fuel, gas_first=gas_first, notices=self._notices(r, question),
            gas_monitoring_unavailable=any(
                a.kind == "GAS_MONITORING_UNAVAILABLE" and a.state == "active" for a in alerts),
        )

    def _notices(self, r: Route, question: str) -> list[str]:
        """What the home knows and a person should hear, whether or not a model thinks of it."""
        out, rule, number = [], self.policy.rules.extreme, self.inv.emergency_number
        if has_any(normalise(question), self.lex.danger_terms):
            out.append(in_case_text(number))
        rooms = []
        for d in self.inv.devices:
            for c in d.channels:
                if c.measurand == "air_temperature" and d.zone_id in self.inv.zones:
                    now = channel_now(self.store, c, d.zone_id, self.boot_id, self.now_ns, self.policy.rules.certainty).current
                    if now is not None:
                        rooms.append((round(now.value, c.decimals), self.inv.zones[d.zone_id].label.lower()))
        if rooms:
            (high, hot), (low, cold) = max(rooms), min(rooms)
            if high >= rule.hot_c:
                out.append(heat_text(hot, f"{high:g} °C", high <= rule.fan_up_to_c, f"{rule.fan_up_to_c:g} °C", number))
            elif low <= rule.cold_c:
                out.append(cold_text(cold, f"{low:g} °C", number))
        if "mould" in r.reports:
            out.append(MOULD)
        if {"air_temperature", "set_temperature"} & set(r.quantities):
            out += [no_help_text(c.label, self.inv.zones[c.zone_id].label.lower()) for c in self.inv.controls
                    if c.zone_id in r.zones and self._settings.get(c.zone_id, {}).get("reason") == NO_HELP]
        return out

    def _look_up(self, question: str, r: Route, manuals: Manuals) -> Quote | None:
        """A passage for a question about how something works, or for one that nothing measured here answers.

        If it is all the question was about, the readings of the rooms are left out: they would only be in the way.
        """
        text = normalise(question)
        how_to, unknown = has_any(text, self.lex.manual_terms), "off_topic" in r.abstain_on
        if not (how_to or unknown) or "command" in r.abstain_on or any(self.lex.occupant_reports[x].urgent for x in r.reports) or r.follows or has_any(text, self.lex.people) or not manuals.titles:
            return None
        if any(a.kind == "GAS_RESPONSE_ELEVATED" and a.state == "active" for a in self.store.open_alerts()):
            return None
        quote = manuals.search(question)
        good = quote is not None and quote.good
        if r.general or unknown:
            if good or how_to:
                r.quantities, r.stats, r.general, r.wants_advice = [], [], False, False
                r.abstain_on = [] if good else ["not_in_manuals"]
            if not good and how_to:
                near = f" Page {quote.page} of “{quote.title}” comes closest." if quote and quote.sure >= CLOSEST else ""
                self._missing = f"I did not find a clear answer in the documents I have.{near} If you need help now, call {self.inv.emergency_number}."
        return quote if good else None

    def _wanted(self, r: Route, active: list[str]) -> set[str]:
        wanted = set(r.quantities)
        if r.wants_advice:   # advice must be able to cite the readings that justify it
            for cid in active:
                wanted |= {b.quantity for b in self.policy.rules.conditions[cid].all}
        return wanted

    def _zone(self, zone_id: str, r: Route, channels: list[ChannelNow], active: list[str]) -> None:
        wanted = self._wanted(r, active)
        for c in channels:
            for q in c.channel.may_claim:
                if q in wanted:
                    self._channel(c, q, r)
        self._climate(zone_id, wanted, r, channels, active)
        if "set_temperature" in wanted and self.inv.control_of(zone_id):
            self._setting(zone_id, asked=not r.general)

    def _setting(self, zone_id: str, asked: bool) -> None:
        """What a person asked for, and what the equipment last did. It is not a reading of the room."""
        control, target = self.inv.control_of(zone_id), self._targets.get(zone_id)
        row = self._settings.get(zone_id, {})
        if target is None and row.get("doing") in ("cooling", "heating"):
            target = row.get("target_c")                 # Auto runs it, so nobody set a number by hand
        if target is None:
            if asked:
                self._add(kind="unavailable", quantity="set_temperature", zone_id=zone_id,
                          reason=f"Nobody has set a temperature for the {control.label} in {self.inv.zones[zone_id].label}.")
            return
        doing = self._settings.get(zone_id, {}).get("doing")
        self._add(kind="setting", quantity="set_temperature", zone_id=zone_id, value=target, unit="degC",
                  decimals=1 if target % 1 else 0,
                  state_label=f"The {control.label} is {doing}." if doing in ("cooling", "heating") else None)

    def _channel(self, c: ChannelNow, quantity: str, r: Route) -> None:
        ch = c.channel
        name = self.policy.subject(quantity, self.inv.zones[c.zone_id].label)
        if c.current is None:
            self._add(kind="unavailable", quantity=quantity, channel_ids=[ch.channel_id], zone_id=c.zone_id,
                      reason=f"{name} is not available: {c.reason}.", origin=c.origin,
                      obs_first=c.last_good.id if c.last_good else None,
                      obs_last=c.last_good.id if c.last_good else None)
            return
        o = c.current
        self._add(
            kind="measured", quantity=quantity, metric="latest", channel_ids=[ch.channel_id], zone_id=c.zone_id,
            value=o.value, unit=ch.unit, decimals=ch.decimals, accuracy=ch.accuracy,
            state_label=(ch.state_labels or {}).get(int(o.value)), age_s=round(c.age_s, 1),
            quality=o.quality, flags=o.flags, caveats=self._caveats(quantity, o.flags),
            certainty=c.certainty, low=c.low, high=c.high, wrong=c.wrong,
            origin=o.origin, obs_first=o.id, obs_last=o.id)
        if not ch.state_labels:
            self._history(c, quantity, name, r)

    def _history(self, c: ChannelNow, quantity: str, name: str, r: Route) -> None:
        ch, rule = c.channel, self.policy.rules.trend
        rows = self.store.window(ch.channel_id, self.boot_id, self.now_ns - int(rule.window_s * 1e9), c.origin)
        w = derive.usable(rows)
        if w.span_s < rule.min_span_s:
            if r.stats or (r.wants_trend and not r.trend_optional):
                self._add(kind="unavailable", quantity=quantity, metric="trend", channel_ids=[ch.channel_id],
                          zone_id=c.zone_id, origin=c.origin,
                          reason=f"{name} has no trend yet: "
                                 f"there are only {duration(w.span_s)} of usable readings.")
            return
        window_s = max(60, round(w.span_s / 60) * 60)
        common = dict(
            kind="derived", quantity=quantity, channel_ids=[ch.channel_id], zone_id=c.zone_id, unit=ch.unit,
            decimals=ch.decimals, window_s=window_s, n_used=len(w.points), n_excluded=w.n_excluded,
            quality=Quality.DEGRADED if w.flags else Quality.VALID, flags=sorted(w.flags),
            certainty="unsure" if c.certainty == "unsure" else None,      # past readings are not judged one by one
            caveats=self._caveats(quantity, w.flags), origin=c.origin, obs_first=w.first_id, obs_last=w.last_id)
        min_change = ch.trend_min_change if ch.trend_min_change is not None else 3 * ch.resolution
        change, direction = derive.trend(w, min_change)
        self._add(metric="trend", value=change, direction=direction, **common)
        self._record("trend", [ch.channel_id], change, w.first_id, w.last_id, len(w.points), w.n_excluded, window_s)
        for stat in r.stats:
            value = derive.statistic(stat, w)
            self._add(metric=stat, value=value, **common)
            self._record(stat, [ch.channel_id], value, w.first_id, w.last_id, len(w.points), w.n_excluded, window_s)

    def _climate(self, zone_id, wanted: set[str], r: Route, channels: list[ChannelNow], active: list[str]) -> None:
        names = [q for q in ("dew_point", "heat_index") if q in wanted]
        if r.general and "hot_and_humid" not in active:
            names = []       # a general question gets the readings, not every formula
        if not names:
            return
        by = {}
        for c in channels:
            by.setdefault(c.channel.measurand, c)
        t, h = by.get("air_temperature"), by.get("relative_humidity")
        for q in names:
            value = None
            if t and h and t.current and h.current:
                value = (dew_point_c if q == "dew_point" else heat_index_c)(t.current.value, h.current.value)
            if value is None:
                self._add(kind="unavailable", quantity=q, zone_id=zone_id,
                          reason=f"{self.policy.subject(q, self.inv.zones[zone_id].label)} is not available: "
                                 "it needs a good temperature reading and a good humidity reading.")
                continue
            ids = [t.channel.channel_id, h.channel.channel_id]
            obs = sorted((t.current.id, h.current.id))
            flags = sorted({*t.current.flags, *h.current.flags})
            self._add(
                kind="derived", quantity=q, metric=q, channel_ids=ids, zone_id=zone_id, value=value,
                unit="degC", decimals=max(t.channel.decimals, h.channel.decimals), n_used=2, n_excluded=0,
                age_s=round(max(t.age_s, h.age_s), 1), quality=Quality.DEGRADED if flags else Quality.VALID,
                certainty="unsure" if "unsure" in (t.certainty, h.certainty) else None,
                flags=flags, caveats=self._caveats(q, flags), origin=t.origin, obs_first=obs[0], obs_last=obs[1])
            self._record(q, ids, value, *obs, 2, 0)

    def _not_measurable(self, quantity: str, r: Route) -> None:
        q = self.lex.quantities[quantity]
        if quantity in OUR_LIMITS:
            self._add(kind="unavailable", quantity=quantity, label=q.label, reason=self._our_limit(quantity, r))
            return
        elsewhere = [
            self.inv.zones[d.zone_id].label for d in self.inv.devices for c in d.channels
            if quantity in c.may_claim and d.zone_id not in r.zones]
        if elsewhere:
            here = " or ".join(self.inv.zones[z].label for z in r.zones)
            reason = f"Nothing in {here} measures this. There is a sensor in {', '.join(sorted(set(elsewhere)))}."
        else:
            reason = q.unavailable_reason or f"No installed sensor measures this: {q.label.lower()}."
        self._add(kind="unavailable", quantity=quantity, label=q.label, reason=reason)

    def _our_limit(self, quantity: str, r: Route) -> str:
        rooms = [z.label for z in self.inv.zones.values()]
        listed = " and ".join([", ".join(rooms[:-1]), rooms[-1]] if len(rooms) > 1 else rooms)
        if quantity == "not_in_manuals":
            return self._missing
        if quantity == "room_without_sensors":
            return f"There are no sensors {' or '.join(r.no_sensors)}. I can only tell you about: {listed}."
        if quantity == "command":
            return "I set or switch something only when you say yes. " + (
                "You can also do it yourself, on the page of each room." if self.inv.controls or self.inv.switches
                else "Nothing in this home can be set from here.")
        return (f"I can only answer questions about this home, in English. I have sensors in: {listed}. "
                f"If you need help now, call {self.inv.emergency_number}.")

    def _actions(self, r: Route, conditions: dict[str, list[str]], perhaps: set[str], known: set[str]) -> dict[str, str]:
        """Which actions are allowed right now, and the condition that allows each."""
        if not r.wants_advice:
            return {}
        reasons: dict[str, str] = {}

        def by_reports(first: bool) -> None:
            for rid in r.reports:
                report = self.lex.occupant_reports[rid]
                if report.outranks_range is first:
                    for a in report.actions:
                        reasons.setdefault(a, report.label)

        # At most three pieces of advice are shown. What somebody feels comes first, such as "too hot". A vague word such as
        # "stuffy" comes last: put first, it once suggested a fan in a cold room.
        by_reports(True)
        many = len(self.inv.zones) > 1
        reports = [self.lex.occupant_reports[x] for x in r.reports]
        # "I feel too hot" in a room below the saved range: believe the person, not the range.
        felt = {a for x in reports if x.outranks_range for a in x.actions}
        avoid = {a for cid in perhaps.union(*conditions.values()) for a in self.policy.rules.conditions[cid].avoid} - felt
        avoid |= {a for a, x in self.policy.actions.actions.items() if x.must_know and x.must_know not in known} - felt
        hot = [o.value for z in r.zones for d in self.inv.devices if d.zone_id == z for c in d.channels if c.measurand == "air_temperature"
               and (o := channel_now(self.store, c, z, self.boot_id, self.now_ns, self.policy.rules.certainty).current)]
        if hot and max(hot) > self.policy.rules.extreme.fan_up_to_c:
            avoid.add("use_fan")                         # however hot somebody feels: it warms the body then
        # What the equipment already does is not worth suggesting.
        doing = {self._settings.get(z, {}).get("doing") for z in r.zones}
        avoid |= {a for a, d in (("ac_cooling", "cooling"), ("use_heater", "heating")) if d in doing}
        for z, ids in conditions.items():
            for cid in ids:
                cond = self.policy.rules.conditions[cid]
                if felt & set(cond.avoid):
                    continue
                why = f"{self.inv.zones[z].label} is {cond.label[0].lower()}{cond.label[1:]}" if many else cond.label
                for a in cond.actions:
                    reasons.setdefault(a, why)
        by_reports(False)
        return {
            a: why for a, why in reasons.items()
            if a not in avoid and self.policy.actions.actions[a].requires in (None, *self.equipment)}

    def _profile_item(self) -> None:
        p, c, h = self.profile, unit_label("degC", self.lex), unit_label("pct", self.lex)
        has = ", ".join(e.replace("_", " ") for e in self.equipment) or "none listed"
        self._add(kind="profile", label="Your preferences", text=(
            f"{p.temp_min_c:g} to {p.temp_max_c:g} {c}, {p.rh_min_pct:g} to {p.rh_max_pct:g} {h} humidity. "
            f"Equipment: {has}."))
