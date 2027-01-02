"""Everything the api does, without HTTP. Routes in app.py only translate."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from copilot import settings
from pydantic import ValidationError

from copilot.contracts import CopilotResponse, EvidencePack, GateResult, Inventory, Origin, Profile, Quality, RemoteReading
from copilot.evidence import ChannelNow, PackBuilder, Route, channel_now, measurable
from copilot.gate import gate, ordered
from copilot.gate.render import how_sure
from copilot.evidence.manuals import Manuals
from copilot.evidence.router import OUR_LIMITS
from copilot.evidence.telemetry import raw_telemetry
from copilot.llm import LLMProvider, LLMRequest, TemplateProvider, pipeline
from copilot.llm.baseline import direct_request
from copilot.llm.prompt import build_request
from copilot.policy import Policy
from copilot.policy.needs import NO_HELP
from copilot.policy.hazard import alert_text, fire_text, fuel_text, not_over_text, reported_smell_text, unwell_text, what_happened
from copilot.policy.text import normalise, says, unit_label
from copilot.sensors import registry
from copilot.store import ApiStore, Clock, utc_now

from . import home, photos
from .voice import Ears, Heard
from .archive import KEEP, Archive, Unavailable
from .library import Library
from .plans import Plans
from .proposals import Proposal, covered, proposals

if TYPE_CHECKING:                        # cameras.py reads the inventory through this file
    from .cameras import Cameras
    from .sounds import Sounds

log = logging.getLogger("copilot.api")

EDGE_SILENT_S = 5.0
HOUR_S, WEEK_S = 3600, int(KEEP.total_seconds())
FOLLOW_UP_WITHIN = timedelta(minutes=5)     # after this, a question stands on its own
OFFER_FOR = timedelta(minutes=15)           # after this, the home may have changed too much for an old suggestion
SMELL_AGAIN = timedelta(minutes=30)         # one report of a smell is enough for this long
MESSAGE_LIMIT, MESSAGE_WINDOW = 6, timedelta(minutes=10)


class NoModel(RuntimeError):
    """Only the built-in template answers are available, so there is nothing to compare."""


class NotNow(RuntimeError):
    """What the person said yes to cannot be done any more, and why."""


class TooManyMessages(RuntimeError):
    pass


class EdgeNotReady(RuntimeError):
    """The edge process has never run against this database."""


@dataclass
class Edge:
    """What the edge process last said about itself."""

    inventory: Inventory
    session_id: str
    boot_id: str
    clock_ok: bool
    heartbeat_age_s: float | None      # None when the heartbeat is from another boot

    @property
    def running(self) -> bool:
        return self.heartbeat_age_s is not None and self.heartbeat_age_s <= EDGE_SILENT_S


class Service:
    """One home. Several homes are several of these, each with its own database: see building.py."""

    def __init__(self, db: str, policy: Policy, providers: LLMProvider | list[LLMProvider], clock=None, pool=None,
                 side: str = "home", archive: Archive | None = None):
        self.db, self.policy, self.side, self.archive = db, policy, side, archive
        given = providers if isinstance(providers, list) else [providers]
        self.providers = [p for p in given if p.name != "template"]     # asked in this order
        self.clock = clock or Clock()
        self.template = TemplateProvider(policy)
        # Homes share one queue, because they share one model.
        self._pool = pool or ThreadPoolExecutor(max_workers=1, thread_name_prefix="llm")
        self._pending: set[int] = set()
        self._inventories: dict[str, Inventory] = {}
        self._stop = threading.Event()
        self._mark_lock, self._mark_db = threading.Lock(), None
        self.photo_dir = Path(db).parent / "photos"
        self.library: Library | None = None      # set by the building, with the home this is a side of
        self.home_id: str | None = None
        self.cameras: Cameras | None = None      # what watches the shared places, when there are any
        self.sounds: Sounds | None = None        # the same for microphones beside machines
        self.plans: Plans | None = None          # plans of the building, for the shape of the rooms
        self.ears: Ears | None = None            # listens to spoken questions, on this machine. One for all homes
        with self.open() as s:
            s.init_schema()

    def open(self) -> ApiStore:
        return ApiStore(self.db)

    def close(self) -> None:
        with self._mark_lock:
            if self._mark_db is not None:
                self._mark_db.close()
                self._mark_db = None
        self._stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    # --------------------------------------------------------------------- edge

    def simulated(self) -> bool:
        """No real sensor in this home. False when that is not known."""
        try:
            with self.open() as s:
                return all(registry.origin_of(d.driver) is not Origin.LIVE for d in self.edge(s).inventory.devices)
        except EdgeNotReady:
            return False

    def gas_alert(self) -> bool:
        """A running edge process says that gas is suspected right now."""
        with self.open() as s:
            try:
                return self.edge(s).running and any(
                    a.kind == "GAS_RESPONSE_ELEVATED" and a.state == "active" for a in s.open_alerts())
            except EdgeNotReady:
                return False

    def receive(self, readings: list[RemoteReading]) -> int:
        """From a Raspberry Pi somewhere else. The edge process here picks them up and checks them like any other."""
        with self.open() as s:
            s.save_remote(readings, self.clock.mono_ns())
        return len(readings)

    def edge(self, s: ApiStore) -> Edge:
        row = s.edge_status()
        if row is None:
            raise EdgeNotReady
        h = row["inventory_hash"]
        if h not in self._inventories:
            self._inventories[h] = s.inventory(h)
        same_boot = row["boot_id"] == self.clock.boot_id
        return Edge(
            inventory=self._inventories[h], session_id=row["session_id"], boot_id=row["boot_id"],
            clock_ok=bool(row["clock_synced"]),
            heartbeat_age_s=(self.clock.mono_ns() - row["mono_ns"]) / 1e9 if same_boot else None)

    def _channels(self, s: ApiStore, e: Edge) -> list[ChannelNow]:
        now = self.clock.mono_ns()
        # After a reboot, monotonic times from the old boot mean nothing. Asking for
        # the current boot's rows makes every old channel come back as missing.
        return [channel_now(s, c, d.zone_id, self.clock.boot_id, now, self.policy.rules.certainty)
                for d in e.inventory.devices for c in d.channels]

    # -------------------------------------------------------------------- state

    def health(self) -> dict:
        with self.open() as s:
            try:
                e = self.edge(s)
            except EdgeNotReady:
                return {"edge": "never_started", "photos": self.photo_mode, "voice": self.voice_mode, **self._provider_view()}
            gas = any(c.hazard for c in e.inventory.channels)
            down = not e.running or any(a.kind == "GAS_MONITORING_UNAVAILABLE" for a in s.open_alerts())
            return {
                "edge": "running" if e.running else "silent",
                "heartbeat_age_s": e.heartbeat_age_s,
                "clock_ok": e.clock_ok,
                **self._provider_view(),
                "photos": self.photo_mode,
                "voice": self.voice_mode,
                "gas_monitoring": "not_installed" if not gas else "unavailable" if down else "watching",
                "session_id": e.session_id,
            }

    def _provider_view(self) -> dict:
        """`hosted` is true if any model in the chain is online, because any of them may get a question."""
        online = next((p.name for p in self.providers if p.hosted), None)
        return {"provider": online or (self.providers[0].name if self.providers else "template"),
                "models": [p.name for p in self.providers], "hosted": online is not None}

    def _photo_models(self) -> list[LLMProvider]:
        return [p for p in self.providers
                if p.sees_images and (not p.hosted or settings.flag("COPILOT_HOSTED_PHOTOS"))]

    @property
    def voice_mode(self) -> str:
        return "on" if self.ears else "off"

    def listen(self, sound: bytes) -> dict:
        """What somebody said, as text. Nothing is asked yet and nothing is stored: the screen sends the text like a typed one.

        When it is not sure, the person sees the words first. Except for a report of gas, fire or somebody ill: those get
        their fixed steps at once, because waiting could cost more than a wrong alarm."""
        heard: Heard = self.ears.listen(sound)
        text = normalise(heard.text)
        urgent = bool(text) and any(r.urgent and says(text, r) for r in self.policy.lexicon.occupant_reports.values())
        return {"text": heard.text, "ask_now": heard.sure or urgent}

    @property
    def photo_mode(self) -> str:
        """`ask_first` means a photo could leave this network, so the person must agree each time."""
        models = self._photo_models()
        return "off" if not models else "ask_first" if any(p.hosted for p in models) else "local"

    def home(self) -> dict:
        """The resident monitor's whole world."""
        with self.open() as s:
            e = self.edge(s)
            channels = self._channels(s, e)
            alerts = s.open_alerts("resident")
            profile = s.profile(self.policy.default_profile)
            notices = s.notices(1)
            return {
                "origin": self._origin(channels),
                "electricity": bool(e.inventory.meters),
                "rooms": home.rooms(e.inventory, [c for c in channels if c.channel.measurand != "electricity_used"], self.policy, profile, alerts, self._climate(s, e), self._switches(s, e),
                                    self.plans.shapes(self.home_id) if self.plans else None),
                "auto": s.auto_since() is not None,
                "unread": s.unread(),
                "notice": {"id": notices[0]["id"], "text": notices[0]["text"], "ts_utc": notices[0]["ts_utc"]}
                          if notices and notices[0]["read_utc"] is None else None,
                "range": profile.model_dump(exclude={"equipment"}),
                "alerts": [{"id": a.id, "active": a.state == "active", "text": a.text, "raised_utc": a.raised_utc,
                            "cleared_utc": a.cleared_utc, "seen": a.acked_utc is not None}
                           for a in alerts if a.kind == "GAS_RESPONSE_ELEVATED"],
                "latest_event_ask": s.latest_ask_id("event"),
            }

    def home_history(self, window_s: int, step_s: int) -> dict:
        """The last hour comes from the home's own readings. What it lacks, and anything older, from the archive."""
        with self.open() as s:
            since_s = self._tenancy_age_s(s)
            h = home.history(s, self.edge(s).inventory, self.clock, min(window_s, HOUR_S), step_s, since_s)
        steps = window_s // step_s
        for quantities in h["rooms"].values():
            for q, line in quantities.items():
                quantities[q] = [None] * (steps - len(line)) + line
        h |= {"steps": steps, "longest_s": WEEK_S if self.archive else HOUR_S}
        if self.archive:
            try:
                kept = self.archive.read(self.side, h["origin"], window_s, step_s)
            except Unavailable:
                kept = {}                # what is missing shows as not known
            for (zone_id, q), values in kept.items():
                if (line := h["rooms"].get(zone_id, {}).get(q)) is None:
                    continue
                for ago, value in values.items():
                    if 0 <= ago < steps and line[-1 - ago] is None and (ago + 1) * step_s <= since_s:
                        line[-1 - ago] = round(value, 1)
        return h

    def recent_history(self, window_s: int, step_s: int) -> dict | None:
        """What the archive saves. None without readings, or when the time cannot be trusted."""
        try:
            with self.open() as s:
                e = self.edge(s)
                return home.history(s, e.inventory, self.clock, window_s, step_s, self._tenancy_age_s(s)) \
                    if self.clock.synced() else None
        except EdgeNotReady:
            return None

    def _tenancy_age_s(self, s: ApiStore) -> float:
        """A new tenant sees nothing from before they moved in."""
        started = s.tenancy_started()
        if started is None:
            return float("inf")
        return (datetime.fromisoformat(utc_now()) - datetime.fromisoformat(started)).total_seconds()

    # ------------------------------------------------------- temperature control

    def _climate(self, s: ApiStore, e: Edge) -> dict[str, dict]:
        """Room -> what can be set there, what a person asked for and what the equipment is doing."""
        targets, last, hands = s.targets(), s.climate(), s.by_hand()
        out = {}
        for c in e.inventory.controls:
            row, target = last.get(c.zone_id), targets.get(c.zone_id)
            current = e.running and row is not None and row["session_id"] == e.session_id
            out[c.zone_id] = {
                "label": c.label, "can": c.can, "min_c": c.min_c, "max_c": c.max_c, "step_c": c.step_c,
                "target_c": target, "auto": hands is not None and c.zone_id not in hands,
                "doing": "unknown" if not current else "changing" if row["target_c"] != target else row["doing"],
                "reason": row["reason"] if current else None,
                "helps": not (current and row["reason"] == NO_HELP)}
        return out

    def day_plans(self) -> list[dict]:
        """What Auto plans for the next day, where equipment plans ahead (edge/ahead.py). Nothing while gas is suspected or a smell is reported."""
        with self.open() as s:
            e, plans, now = self.edge(s), s.day_plans(), datetime.fromisoformat(utc_now())
            hands = s.by_hand()
        held = self.switching_held()
        out = []
        for c in (c for c in e.inventory.controls if c.plan_ahead):
            row = plans.get(c.control_id)
            fresh = (row is not None and e.running and row["session_id"] == e.session_id and hands is not None and c.zone_id not in hands and not held
                     and (now - datetime.fromisoformat(row["ts_utc"])).total_seconds() < 1.5 * row["plan"]["step_s"])
            out.append({"control_id": c.control_id, "label": c.label, "zone_label": e.inventory.zones[c.zone_id].label, "plan": row["plan"] if fresh else None})
        return out

    def set_climate(self, zone_id: str, target_c: float | None) -> dict:
        """Only a person calls this, or says yes to it. Auto works in the edge process (DESIGN.md, rule 12)."""
        with self.open() as s:
            e = self.edge(s)
            c = e.inventory.control_of(zone_id)
            if c is None:
                raise LookupError("Nothing in this room can be set from here.")
            if target_c is not None:
                if not c.min_c <= target_c <= c.max_c:
                    raise ValueError(f"Choose from {c.min_c:g} to {c.max_c:g} °C.")
                target_c = round(round((target_c - c.min_c) / c.step_c) * c.step_c + c.min_c, 2)
            s.add_setpoint(zone_id, target_c)
            return self._climate(s, e)[zone_id]

    def _switches(self, s: ApiStore, e: Edge) -> dict[str, list[dict]]:
        """Room -> what can be switched there, as a person asked for it and as it is."""
        wishes, last = (s.switch_wishes(), s.switches()) if e.inventory.switches else ({}, {})
        hands = s.by_hand() if e.inventory.switches else None
        out: dict[str, list[dict]] = {}
        for w in e.inventory.switches:
            row, on, auto = last.get(w.switch_id), wishes.get(w.switch_id, False), hands is not None and w.switch_id not in hands
            if auto and row is not None:
                on = bool(row["wanted"])
            current = e.running and row is not None and row["session_id"] == e.session_id
            out.setdefault(w.zone_id, []).append({
                "switch_id": w.switch_id, "label": w.label, "kind": w.kind, "on": on, "auto": auto,
                "doing": "unknown" if not current else "changing" if bool(row["wanted"]) != on else row["doing"],
                "reason": row["reason"] if current else None})
        return out

    def set_switch(self, switch_id: str, on: bool) -> dict:
        """Only a person calls this, or says yes to it."""
        with self.open() as s:
            e = self.edge(s)
            w = next((w for w in e.inventory.switches if w.switch_id == switch_id), None)
            if w is None:
                raise LookupError("There is no such switch in this home.")
            s.add_switch_wish(switch_id, on)
            return next(x for x in self._switches(s, e)[w.zone_id] if x["switch_id"] == switch_id)

    def _offers(self, s: ApiStore, r: dict, actions: list[str] | None = None) -> list[Proposal]:
        """What one answer offers to do. By default everything the rules allowed for that question."""
        pack: EvidencePack = r["pack"]
        if r["asked_from"] == "dashboard" or r["asked_utc"] < self._ago(OFFER_FOR):
            return []
        e = self.edge(s)
        found = proposals(pack, e.inventory, s.profile(self.policy.default_profile), self.policy,
                          s.targets(), pack.allowed_actions if actions is None else actions)
        fans = {w.switch_id for w in e.inventory.switches if w.kind == "fan"}
        if not any(p.switch_id in fans for p in found):
            return found
        # Moving air only cools people up to a certain heat, so above it, or when the heat is not known, a person decides.
        cools = {c.zone_id for c in self._channels(s, e) if c.channel.measurand == "air_temperature" and c.current
                 and c.current.value <= self.policy.rules.extreme.fan_up_to_c}
        return [replace(p, ask_first=p.switch_id in fans and p.zone_id not in cools) for p in found]

    def _by_auto(self, s: ApiStore, ask_id: int, answer: GateResult) -> None:
        """With Auto on, what its standing yes covers is done without asking (DESIGN.md, rule 12).

        `answer` is always our own built-in one, so no language model has a say in what is switched.
        A room that Auto already looks after is left to it: setting it by hand would stop Auto there for two hours.
        """
        hands = s.by_hand()
        if hands is None or self.switching_held():
            return
        r, profile = s.latest_response(ask_id), s.profile(self.policy.default_profile)
        advised = [d.claim.action_id for d in answer.decisions if d.rendered and d.claim.type == "recommendation"]
        for p in self._offers(s, r, advised):
            its = (p.switch_id or p.zone_id) not in hands
            if not covered(p, profile, its):
                continue
            if p.needed and its and not p.ordered:
                s.add_permission(ask_id, p.key, f"Auto is on and looks after the {self.edge(s).inventory.zones[p.zone_id].label.lower()}. You need not do anything.")
                continue
            if p.switch_id:
                self.set_switch(p.switch_id, p.on)
            else:
                self.set_climate(p.zone_id, p.target_c)
            s.add_permission(ask_id, p.key, p.did)

    def _still_to_ask(self, s: ApiStore, r: dict, advised: list[str], said: dict[str, str]) -> list[Proposal]:
        """What needs a yes. Nothing that was answered already, in other numbers, and with Auto on nothing that it covers."""
        hands, profile = s.by_hand(), s.profile(self.policy.default_profile)
        answered = {key.rsplit(":", 1)[0] for key in said}
        return [p for p in self._offers(s, r, advised) if p.key.rsplit(":", 1)[0] not in answered
                and not (hands is not None and covered(p, profile, (p.switch_id or p.zone_id) not in hands))]

    def switching_held(self) -> bool:
        """Gas or smoke is suspected, by a sensor or by a person."""
        with self.open() as s:
            return self.gas_alert() or s.open_smell_report(self._ago(SMELL_AGAIN)) is not None

    def allow(self, ask_id: int, key: str) -> str:
        """The person said yes to one suggestion. What is done comes from here, never from the request or a model."""
        with self.open() as s:
            r = s.latest_response(ask_id)
            if r is None or r["asked_from"] == "dashboard":
                raise LookupError("There is no such answer.")
            if key in (said := s.permissions(ask_id)):
                return said[key]
            offer = next((p for p in self._offers(s, r) if p.key == key), None)
            if offer is None:
                raise NotNow("This suggestion is too old, or it no longer fits. Please ask again.")
            if self.switching_held():
                raise NotNow("Nothing is switched while gas or smoke is suspected.")
            if offer.switch_id:
                self.set_switch(offer.switch_id, offer.on)
            else:
                self.set_climate(offer.zone_id, offer.target_c)
            s.add_permission(ask_id, key, offer.done)
            return offer.done

    def orders(self) -> dict[str, bool | None]:
        """What each connected thing should do now, for a virtual board. None: leave it as it is."""
        with self.open() as s:
            try:
                e = self.edge(s)
            except EdgeNotReady:
                return {}
            state = {"cooling": True, "heating": True, "on": True, "idle": False, "off": False}
            climate, switches = self._climate(s, e), self._switches(s, e)
            return {c.control_id: state.get(climate[c.zone_id]["doing"]) for c in e.inventory.controls} | {
                w["switch_id"]: state.get(w["doing"]) for room in switches.values() for w in room}

    # ------------------------------------------------- messages to the manager

    def _context(self, s: ApiStore, e: Edge) -> list[dict]:
        """What each room was like when a message was sent, so the manager need not ask."""
        climate = self._climate(s, e)
        rooms = home.rooms(e.inventory, self._channels(s, e), self.policy, s.profile(self.policy.default_profile),
                           s.open_alerts(), climate)
        out = []
        for r in rooms:
            values = {x["quantity"]: x["value"] for x in r["readings"]}
            out.append({"room": r["label"], "summary": r["summary"], "gas": r["gas"],
                        "temperature_c": values.get("air_temperature"), "humidity_pct": values.get("relative_humidity"),
                        "set_c": (climate.get(r["zone_id"]) or {}).get("target_c")})
        return out

    def _ago(self, span: timedelta) -> str:
        return (datetime.fromisoformat(utc_now()) - span).isoformat(timespec="milliseconds")

    def send_message(self, kind: str, text: str, zone_id: str | None = None) -> int:
        cfg = self.policy.message_kinds.get(kind)
        if cfg is None or not cfg.offered:
            raise ValueError("Choose what it is about.")
        with self.open() as s:
            e = self.edge(s)
            if zone_id is not None and zone_id not in e.inventory.zones:
                raise ValueError("There is no such room.")
            if s.messages_since(self._ago(MESSAGE_WINDOW)) >= MESSAGE_LIMIT:
                raise TooManyMessages
            return s.add_message(kind=kind, zone_id=zone_id, text=text.strip(), urgent=cfg.urgent,
                                 context=self._context(s, e))

    def _report_smell(self, s: ApiStore, question: str) -> None:
        """The manager sees it at once. The person sees the same fixed steps whether or not this works."""
        try:
            if s.open_smell_report(self._ago(SMELL_AGAIN)) is None:
                s.add_message(kind="smell", zone_id=None, text=question, urgent=True, context=self._context(s, self.edge(s)))
        except Exception:
            log.exception("could not pass on a report of a smell")

    def _message_view(self, m: dict, e: Edge) -> dict:
        kind = self.policy.message_kinds.get(m["kind"])
        zone = e.inventory.zones.get(m["zone_id"])
        return {k: m[k] for k in ("id", "kind", "text", "urgent", "state", "ts_utc", "updated_utc", "replies")} | {
            "label": kind.label if kind else m["kind"], "room": zone.label if zone else None, "zone_id": m["zone_id"]}

    def resident_messages(self) -> dict:
        with self.open() as s:
            e = self.edge(s)
            return {"kinds": [{"id": k, "label": v.label} for k, v in self.policy.message_kinds.items() if v.offered],
                    "messages": [self._message_view(m, e) for m in s.messages(30, private=False)],
                    "notices": [{k: n[k] for k in ("id", "text", "ts_utc")} for n in s.notices()]}

    def mark_read(self) -> None:
        with self.open() as s:
            s.mark_read()

    def staff_messages(self) -> list[dict]:
        with self.open() as s:
            e = self.edge(s)
            return [self._message_view(m, e) | {"context": m["context"]} for m in s.messages(private=True)]

    def reply(self, message_id: int, author: str, text: str, private: bool = False) -> bool:
        with self.open() as s:
            return s.add_reply(message_id, author, text.strip(), private)

    def set_message_state(self, message_id: int, state: str) -> bool:
        with self.open() as s:
            return s.set_message_state(message_id, state)

    # --------------------------------------------------- for the building pages

    def summary(self) -> dict:
        """One home on the building page: what needs a person, and how the rooms are."""
        with self.open() as s:
            counts = s.message_counts()
            out = {"messages": {"new": counts.get("new", 0), "open": sum(n for k, n in counts.items() if k != "done"),
                                "changed_utc": s.messages_changed()},
                   "monitors": len(s.monitors()), "alerts": [], "smell": None, "rooms": [], "origin": None,
                   "sensors": {"total": 0, "answering": 0}, "gas": "unavailable", "edge": "never_started"}
            try:
                e = self.edge(s)
            except EdgeNotReady:
                return out | {"attention": 1}
            channels = self._channels(s, e)
            alerts = s.open_alerts("staff")
            smell = next((m for m in s.messages(20, private=False) if m["kind"] == "smell" and m["state"] == "new"), None)
            rooms = home.rooms(e.inventory, channels, self.policy, s.profile(self.policy.default_profile), alerts,
                               self._climate(s, e))
            hazard = [c for c in channels if c.channel.hazard]
            reacting = any(a.kind == "GAS_RESPONSE_ELEVATED" and a.state == "active" for a in alerts)
            lost = any(a.kind == "GAS_MONITORING_UNAVAILABLE" for a in alerts)
            answering = sum(c.current is not None for c in channels) if e.running else 0
            broken = answering < len(channels) or any((r["climate"] or {}).get("doing") == "failed" for r in rooms)
            gas = ("not_installed" if not hazard else "elevated" if reacting and e.running
                   else "unavailable" if lost or not e.running else "watching")
            outside = any(r["conditions"] for r in rooms) and e.running
            waiting = any(a.kind == "GAS_RESPONSE_ELEVATED" for a in alerts)
            return out | {
                "edge": "running" if e.running else "silent", "origin": self._origin(channels), "gas": gas,
                "alerts": [{"id": a.id, "active": a.state == "active", "text": what_happened(a.text), "raised_utc": a.raised_utc,
                            "cleared_utc": a.cleared_utc, "seen": a.acked_utc is not None} for a in alerts if a.kind == "GAS_RESPONSE_ELEVATED"],
                "smell": {"id": smell["id"], "ts_utc": smell["ts_utc"]} if smell else None,
                "sensors": {"total": len(channels), "answering": answering},
                "rooms": [{"label": r["label"], "zone_id": r["zone_id"], "summary": r["summary"],
                           "conditions": r["conditions"], "maybe": r["maybe"], "climate": r["climate"],
                           "readings": [x for x in r["readings"] if x["quantity"] in home.CLIMATE]} for r in rooms],
                # Lower comes first. Gas, then blindness, then broken sensors, then people, then comfort.
                "attention": (0 if gas == "elevated" or smell or waiting else 1 if gas == "unavailable" or not e.running
                              else 2 if broken else 3 if counts.get("new") else 4 if outside else 5),
            }

    def alert_mark(self) -> tuple:
        """Changes whenever an alert starts, ends or is seen. Asked several times a second, so it keeps its connection:
        opening a database takes a hundred times longer than this question."""
        with self._mark_lock:
            if self._mark_db is None:
                if not Path(self.db).exists():       # its edge process has never run
                    return ()
                self._mark_db = sqlite3.connect(self.db, check_same_thread=False, isolation_level=None, timeout=1)
            try:
                return tuple(self._mark_db.execute(
                    "SELECT COUNT(*), COALESCE(SUM(state = 'active'), 0), (SELECT COUNT(*) FROM alert_acks) FROM alerts").fetchone())
            except sqlite3.Error:
                self._mark_db.close()
                self._mark_db = None
                return ()

    def checkup(self) -> list[dict]:
        """Every sensor in this home against the checks, for the page that covers all homes."""
        with self.open() as s:
            e = self.edge(s)
            views = {c.channel.channel_id: self._channel_view(s, c, e) for c in self._channels(s, e)}
            log_rows = s.service_log(200)
            return [
                {k: views[c.channel_id][k] for k in ("channel_id", "zone_label", "label", "hazard", "flags", "reason")} | {
                    "model": d.model, "status": views[c.channel_id]["status"] if e.running else "silent",
                    "needs_burn_in": c.burn_in_s > 0 and not s.burn_in_done(c.channel_id),
                    "calibrated": c.calibration != "none" or s.calibration(c.channel_id) is not None,
                    "serviced_utc": next((r["ts_utc"] for r in log_rows if r["channel_id"] == c.channel_id), None)}
                for d in e.inventory.devices for c in d.channels]

    def service_log(self) -> list[dict]:
        with self.open() as s:
            return s.service_log()

    def add_service(self, text: str, channel_id: str | None) -> None:
        with self.open() as s:
            if channel_id is not None and channel_id not in [c.channel_id for c in self.edge(s).inventory.channels]:
                raise ValueError("There is no such sensor.")
            s.add_service(text.strip(), channel_id)

    def new_tenant(self) -> None:
        """Everything the last tenant wrote, asked, saved or photographed goes, and their screens are signed out."""
        with self.open() as s:
            for path in s.start_tenancy():
                Path(path).unlink(missing_ok=True)

    def limits(self) -> list[dict]:
        return self.inventory()["cannot"]

    def state(self) -> dict:
        with self.open() as s:
            e = self.edge(s)
            channels = self._channels(s, e)
            return {
                "origin": self._origin(channels),
                "zones": [{"zone_id": z, "label": cfg.label} for z, cfg in e.inventory.zones.items()],
                "channels": [self._channel_view(s, c, e) for c in channels],
                "alerts": [a.model_dump() | {"text": what_happened(a.text)} for a in s.open_alerts("staff")],
                "climate": self._climate(s, e),
                "range": s.profile(self.policy.default_profile).model_dump(exclude={"equipment"}),
                "conditions": [
                    {"zone_id": ev["zone_id"], "label": ev["label"], "started_utc": ev["started_utc"]}
                    for ev in s.events(20) if ev["ended_utc"] is None and e.running],
                "latest_event_ask": s.latest_ask_id("event"),
            }

    @staticmethod
    def _origin(channels: list[ChannelNow]) -> str | None:
        found = {c.origin for c in channels}
        return next((o.value for o in (Origin.SIM, Origin.REPLAY, Origin.LIVE) if o in found), None)

    def _channel_view(self, s: ApiStore, c: ChannelNow, e: Edge) -> dict:
        """For staff. What a home's own electricity meter counts stays in that home: it shows when people sleep or are away."""
        ch, shown = c.channel, c.current or c.last_good
        private = {"value": None, "last_good": None, "private": True} if e.inventory.is_private(ch.channel_id) else {}
        return {
            "channel_id": ch.channel_id,
            "zone_id": c.zone_id,
            "zone_label": e.inventory.zones[c.zone_id].label,
            "quantity": ch.measurand,
            "label": ch.label or self.policy.quantity_label(ch.measurand),
            "note": self._note(ch.measurand),
            "unit": unit_label(ch.unit, self.policy.lexicon),
            "decimals": ch.decimals,
            "accuracy": ch.accuracy,
            "hazard": ch.hazard,
            "alarm": ch.alarm.model_dump() if ch.alarm else None,
            "state_label": (ch.state_labels or {}).get(int(shown.value)) if shown else None,
            "status": c.status,
            "reason": c.reason,
            "flags": s.flag_details(shown.id) if shown and c.current else {},
            # Only a current reading is a value. An old one is labelled as the last good one.
            "value": round(c.current.value, ch.decimals) if c.current else None,
            "age_s": round(c.age_s, 1) if c.age_s is not None else None,
            "last_good": round(c.last_good.value, ch.decimals) if c.last_good and not c.current else None,
            "origin": c.origin.value if c.origin else None,
            "certainty": c.certainty, "wrong": c.wrong,
            "how_sure": how_sure(c.certainty, c.low, c.high, ch.unit, self.policy),
        } | private

    def _note(self, quantity: str) -> str | None:
        q = self.policy.lexicon.quantities.get(quantity)
        return q.note if q else None

    def series(self, channel_id: str, window_s: int, points: int = 240) -> dict:
        with self.open() as s:
            e = self.edge(s)
            ch = e.inventory.channel(channel_id)
            now = self.clock.mono_ns()
            newest = s.recent(channel_id, self.clock.boot_id, 1)
            if not newest or e.inventory.is_private(channel_id):
                return {"channel_id": channel_id, "window_s": window_s, "points": []}
            rows = s.window(channel_id, self.clock.boot_id, now - window_s * 10**9, newest[0].origin)
            # Thin good rows for drawing, but never drop a flagged one.
            step = max(1, len(rows) // points)
            return {
                "channel_id": channel_id, "window_s": window_s, "decimals": ch.decimals,
                "points": [
                    {"t": -round((now - o.mono_ns) / 1e9, 1), "v": o.value, "q": o.quality.value,
                     "flags": [f.value for f in o.flags]}
                    for n, o in enumerate(rows)
                    if o.quality == Quality.INVALID or n % step == 0 or n == len(rows) - 1],
            }

    def inventory(self) -> dict:
        with self.open() as s:
            e = self.edge(s)
            lex = self.policy.lexicon
            can = measurable(e.inventory, lex, list(e.inventory.zones))
            if self.photo_mode != "off":
                can = {*can, "photo_contents"}      # a model that can look at photos is connected
            return {
                "site_id": e.inventory.site_id,
                "devices": [
                    {"device_id": d.device_id, "model": d.model, "zone": e.inventory.zones[d.zone_id].label,
                     "interval_s": d.interval_s,
                     "channels": [
                         {"channel_id": c.channel_id, "measures": self.policy.quantity_label(c.measurand),
                          "unit": unit_label(c.unit, lex), "range": c.range, "accuracy": c.accuracy,
                          "calibration": c.calibration, "hazard": c.hazard, "note": self._note(c.measurand)}
                         for c in d.channels]}
                    for d in e.inventory.devices],
                "can": [lex.quantities[q].label for q in lex.quantities if q in can and q != "photo_contents"],
                "cannot": [
                    {"label": q.label, "reason": q.unavailable_reason}
                    for qid, q in lex.quantities.items() if qid not in can and q.unavailable_reason],
            }

    # ---------------------------------------------------------------- questions

    def _build_pack(self, s: ApiStore, question: str, trigger: str, focus: Route | None,
                    photo: str | None = None, earlier: EvidencePack | None = None, manuals: Manuals | None = None,
                    tenant: bool = False) -> EvidencePack:
        e = self.edge(s)
        builder = PackBuilder(
            s, e.inventory, self.policy, s.profile(self.policy.default_profile),
            boot_id=self.clock.boot_id, now_ns=self.clock.mono_ns(), now_utc=self.clock.utc(), clock_ok=e.clock_ok)
        return builder.build(question, trigger=trigger, focus=focus, photo=photo, earlier=earlier, manuals=manuals,
                             tenant=tenant, recent_gas=tenant and s.recent_gas(self._ago(SMELL_AGAIN)))

    def _earlier(self, s: ApiStore, ask_id: int | None, asked_from: str) -> EvidencePack | None:
        """The question before this one, if it is from the same screen and still fresh in mind."""
        r = s.latest_response(ask_id) if ask_id is not None else None
        if r is None or r["asked_from"] not in (asked_from, "event"):      # never across from monitor to dashboard
            return None
        return r["pack"] if r["asked_utc"] >= self._ago(FOLLOW_UP_WITHIN) else None

    def ask(self, question: str, *, asked_from: str, event_id: int | None = None, focus: Route | None = None,
            snapshot_id: int | None = None, after: int | None = None) -> int:
        """Answer at once from the template. A model's answer replaces it when it is ready.

        `after` is the question whose answer is on the screen, so "And the bedroom?" makes sense.
        """
        trigger = "event" if asked_from == "event" else "user"
        images: list[bytes] = []
        providers = self.providers
        with self.open() as s:
            started = time.perf_counter()
            photo = None
            if snapshot_id is not None:
                shot = s.snapshot(snapshot_id)
                if shot is None:
                    raise ValueError("There is no such photo.")
                photo = "unseen"
                if self.photo_mode != "off":
                    # Only models that can really see it are asked, so none can make up what it shows.
                    photo, images, providers = "attached", [Path(shot["path"]).read_bytes()], self._photo_models()
            manuals = self.library.shelf(self.home_id, staff=asked_from == "dashboard") if self.library else None
            pack = self._build_pack(s, question, trigger, focus, photo, self._earlier(s, after, asked_from), manuals, asked_from == "monitor")
            inventory = self.edge(s).inventory
            ask_id = s.add_ask(trigger, question, asked_from, event_id)
            raw = self.template.generate(LLMRequest(pack=pack))
            result = gate(raw.text, pack, inventory, self.policy)
            s.add_response(ask_id=ask_id, provider="template", model=raw.model, is_fallback=False,
                           fallback_note=None, pack=pack, raw_output=raw.text, gate=result,
                           latency_ms=(time.perf_counter() - started) * 1000)
            if pack.smell_reported and asked_from == "monitor":
                self._report_smell(s, question)
            if asked_from == "monitor":
                self._by_auto(s, ask_id, result)
        # After a report of a gas smell, or of someone ill, only fixed steps are shown, so there is nothing to ask a model.
        # The same goes for "I can only answer questions about this home", and for a passage of a manual, which no model gets.
        only_limits = bool(pack.items) and all(i.kind == "document" or i.quantity in OUR_LIMITS for i in pack.items)
        if providers and not pack.fixed_steps and not only_limits:
            self._pending.add(ask_id)
            self._pool.submit(self._ask_model, ask_id, pack, inventory, result, images, providers)
        return ask_id

    def _ask_model(self, ask_id: int, pack: EvidencePack, inventory: Inventory, template: GateResult,
                   images: list[bytes], providers: list[LLMProvider]) -> None:
        try:
            out = pipeline.run_chain(providers, pack, inventory, self.policy, images)
            with self.open() as s:
                s.add_response(ask_id=ask_id, provider=out.provider, model=out.model,
                               is_fallback=out.note is not None, fallback_note=out.note, pack=pack,
                               raw_output=out.raw_text, gate=out.result if out.raw_text else template,
                               latency_ms=out.latency_ms, attempts=out.attempts, first_pass_ok=out.first_pass_ok,
                               failed=out.failed)
        except Exception:
            log.exception("could not store the model's answer")
        finally:
            self._pending.discard(ask_id)

    def _shown(self, s: ApiStore, r: dict) -> GateResult:
        if not r["is_fallback"]:
            return r["gate"]
        # Nothing from the model survived, so show the template answer. The rejected
        # output stays on record with the rule that stopped each claim.
        raw = self.template.generate(LLMRequest(pack=r["pack"]))
        return gate(raw.text, r["pack"], self.edge(s).inventory, self.policy)

    def _urgent(self, s: ApiStore, pack: EvidencePack) -> str | None:
        number = self.edge(s).inventory.emergency_number
        text = (fire_text if pack.fire_reported else reported_smell_text if pack.smell_reported else unwell_text if pack.unwell_reported
                else alert_text if pack.gas_first == "now" else not_over_text if pack.gas_first else fuel_text if pack.fuel_reported else None)
        if text is None:
            return None
        # Ill people beside a sensor that reacts need both.
        return text(number) + (f" {alert_text(number)}" if text is unwell_text and pack.gas_alert_active else "")

    def resident_answer(self, ask_id: int) -> dict | None:
        """The same gated claims, with where each comes from in plain words."""
        with self.open() as s:
            r = s.latest_response(ask_id)
            if r is None or r["asked_from"] == "dashboard":
                return None
            pack: EvidencePack = r["pack"]
            shown, said = self._shown(s, r), s.permissions(ask_id)
            advised = [d.claim.action_id for d in shown.decisions if d.rendered and d.claim.type == "recommendation"]
            return {
                "ask_id": ask_id, "question": r["question"], "trigger": r["trigger"], "origin": pack.origin,
                "pending": ask_id in self._pending, "standard_answer": r["is_fallback"],
                "urgent": self._urgent(s, pack), "gas_alert_active": pack.gas_alert_active,
                "notices": [] if pack.fixed_steps else pack.notices,
                "manager_told": pack.smell_reported and s.open_smell_report(self._ago(SMELL_AGAIN)) is not None,
                # Only the fixed steps, if there are any: a normal reading must not talk anyone out of leaving.
                "claims": [] if pack.fixed_steps else [
                    {"type": c.type, "text": c.text, "note": c.note, "caveats": c.caveats, "certainty": c.certainty, "how_sure": c.how_sure,
                     "basis": list(dict.fromkeys(home.basis(pack.get(h)) for h in c.evidence))}
                    for c in ordered(shown) if not (said and any(pack.get(h).quantity == "command" for h in c.evidence))],
                "offers": [{"key": p.key, "ask": p.ask, "why": p.why} for p in self._still_to_ask(s, r, advised, said)],
                "allowed": list(dict.fromkeys(said.values())),
            }

    def answer(self, ask_id: int) -> dict | None:
        """For the dashboard. A resident's question stays between them and the monitor."""
        with self.open() as s:
            r = s.latest_response(ask_id)
            if r is None or r["asked_from"] == "monitor":
                return None
            pack: EvidencePack = r["pack"]
            result: GateResult = r["gate"]
            shown = self._shown(s, r)
            return {
                "ask_id": ask_id,
                "response_id": r["id"],
                "question": r["question"],
                "trigger": r["trigger"],
                "asked_utc": r["asked_utc"],
                "origin": pack.origin,
                "pending": ask_id in self._pending,
                "provider": "template" if r["is_fallback"] else r["provider"],
                "fallback_note": r["fallback_note"],
                "claims": [c.model_dump() for c in ordered(shown)],
                "evidence": {i.handle: self._evidence_view(i) for i in pack.items},
                # Which rule stopped a claim, but never its text: blocked wording does not
                # reach a screen. The full record is in the responses table.
                "blocked": [d.rule for d in result.decisions if d.status == "reject"],
                "reworded": sum(1 for d in result.decisions if d.status == "accept_templated"
                                and d.rule == "G9" and d.claim.type not in ("unavailable", "visual", "document")),
                "gas_alert_active": pack.gas_alert_active,
                "urgent": self._urgent(s, pack),
                "notices": [] if pack.fixed_steps else pack.notices,
                "latency_ms": round(r["latency_ms"], 1),
            }

    def _evidence_view(self, i) -> dict:
        view = i.model_dump(exclude_none=True, exclude={"obs_first", "obs_last"})
        view["shown"] = i.shown
        view["unit_label"] = unit_label(i.unit, self.policy.lexicon)
        return view

    def evidence(self, response_id: int, handle: str) -> dict | None:
        """One piece of evidence, traced back to its raw rows."""
        with self.open() as s:
            r = s.response(response_id)
            item = r["pack"].get(handle) if r and r["asked_from"] != "monitor" else None
            if item is None:
                return None
            rows, total = [], 0
            if item.obs_first is not None:
                for cid in item.channel_ids:
                    total += s.count_id_range(cid, item.obs_first, item.obs_last)
                    rows += s.by_id_range(cid, item.obs_first, item.obs_last)
            rows.sort(key=lambda o: o.id, reverse=True)
            return {
                "item": self._evidence_view(item),
                "total_rows": total,
                "rows": [
                    {"id": o.id, "channel_id": o.channel_id, "value": o.value, "raw": o.raw,
                     "error": o.error, "ts_utc": o.ts_utc, "clock_synced": o.clock_synced,
                     "origin": o.origin.value, "quality": o.quality.value, "flags": s.flag_details(o.id)}
                    for o in rows[:60]],
            }

    # ------------------------------------------------------------------- alerts

    def alerts(self) -> dict:
        with self.open() as s:
            seen = s.acks()
            return {"alerts": [a.model_dump() | {"seen": seen.get(a.id, {}), "text": what_happened(a.text)} for a in s.alerts()],
                    "events": s.events()}

    def acknowledge(self, alert_id: int, acked_by: str) -> bool:
        with self.open() as s:
            return s.acknowledge(alert_id, acked_by)

    # ------------------------------------------------------------ for the dashboard

    def add_photo(self, data: bytes) -> int:
        path, digest = photos.save(photos.clean(data), self.photo_dir)
        with self.open() as s:
            return s.add_snapshot(path, "upload", digest)

    def overview(self, window_s: int = 24 * 3600) -> dict:
        """Live figures for the last day, or for as long as the system has run."""
        with self.open() as s:
            e = self.edge(s)
            p = s.profile(self.policy.default_profile)
            now, since = self.clock.mono_ns(), self.clock.mono_ns() - window_s * 10**9
            band = {"air_temperature": (p.temp_min_c, p.temp_max_c), "relative_humidity": (p.rh_min_pct, p.rh_max_pct)}
            comfort, data = {}, []
            for d in e.inventory.devices:
                for c in d.channels:
                    good, _, first = s.usable_counts(c.channel_id, self.clock.boot_id, since)
                    ran_s = (now - first) / 1e9 if first else 0
                    expected = max(1, round(ran_s / d.interval_s))
                    data.append({"channel_id": c.channel_id, "label": self.policy.subject(c.measurand, e.inventory.zones[d.zone_id].label),
                                 "usable": good, "expected": expected if first else 0,
                                 "share": min(1.0, good / expected) if first else None, "ran_s": round(ran_s)})
                    if c.measurand not in band:
                        continue
                    newest = s.recent(c.channel_id, self.clock.boot_id, 1)
                    means = s.averages(c.channel_id, self.clock.boot_id, now, window_s, 60, newest[0].origin) if newest else {}
                    lo, hi = band[c.measurand]
                    comfort.setdefault(d.zone_id, {}).setdefault(c.measurand, {
                        "minutes": len(means), "outside": sum(not lo <= v <= hi for v in means.values())})
            responses = s.recent_responses(500)
            return {
                "comfort": [{"zone_id": z, "label": e.inventory.zones[z].label, **v} for z, v in comfort.items()],
                "data": data,
                "answers": {
                    "total": len(responses), "from_monitor": sum(r["asked_from"] == "monitor" for r in responses),
                    "unprompted": sum(r["asked_from"] == "event" for r in responses),
                    "held_back": sum(d.status == "reject" for r in responses for d in r["gate"].decisions),
                    "unknown": sum(any(d.rendered and d.claim.type == "unavailable" for d in r["gate"].decisions) for r in responses)},
            }

    def answer_log(self) -> list[dict]:
        """How recent answers were made. Residents' questions are counted, not shown."""
        with self.open() as s:
            return [
                {"response_id": r["id"], "asked_from": r["asked_from"],
                 "question": None if r["asked_from"] == "monitor" else r["question"],
                 "asked_utc": r["asked_utc"], "provider": r["provider"], "model": r["model"],
                 "failed": r["failed"], "is_fallback": r["is_fallback"], "first_pass_ok": r["first_pass_ok"], "attempts": r["attempts"],
                 "latency_ms": round(r["latency_ms"], 1),
                 "kept": sum(1 for d in r["gate"].decisions if d.rendered),
                 "held_back": [d.rule for d in r["gate"].decisions if d.status == "reject"]}
                for r in s.recent_responses()]

    def trace(self, response_id: int) -> dict | None:
        """Every step behind one answer, for Engineer mode. Blocked wording is included and marked."""
        with self.open() as s:
            r = s.response(response_id)
            if r is None or r["asked_from"] == "monitor":
                return None
            request = build_request(r["pack"], self.policy, trained=r["provider"] == "own")
            return {
                "response_id": response_id, "question": r["question"], "provider": r["provider"], "model": r["model"],
                "attempts": r["attempts"], "first_pass_ok": r["first_pass_ok"], "latency_ms": round(r["latency_ms"], 1),
                "note": r["fallback_note"], "failed": r["failed"], "origin": r["pack"].origin,
                "must_abstain_on": r["pack"].must_abstain_on, "allowed_actions": r["pack"].allowed_actions,
                "evidence": [self._evidence_view(i) for i in r["pack"].items],
                "system": request.system, "prompt": request.prompt, "raw_output": r["raw_output"],
                "decisions": [
                    {"status": d.status, "rule": d.rule, "detail": d.detail, "added_by_gate": d.added_by_gate,
                     "type": d.claim.type if d.claim else None, "said": d.claim.text if d.claim else None,
                     "evidence": d.claim.evidence if d.claim else [],
                     "shown": d.rendered.text if d.rendered else None}
                    for d in r["gate"].decisions],
            }

    def sensors(self) -> dict:
        """The workings of each sensor: wiring, limits, calibration and the latest raw rows."""
        with self.open() as s:
            e = self.edge(s)
            out = []
            for d in e.inventory.devices:
                for c in d.channels:
                    rows = [] if e.inventory.is_private(c.channel_id) else s.recent(c.channel_id, self.clock.boot_id, 30)
                    cfg, judged = c.model_dump(), s.doubt(c.channel_id, self.clock.boot_id)
                    out.append({
                        "device_id": d.device_id, "model": d.model, "driver": d.driver, "bus": d.bus,
                        "interval_s": d.interval_s, "timeout_s": d.timeout_s, "zone": e.inventory.zones[d.zone_id].label,
                        "calibration_values": s.calibration(c.channel_id), "burn_in_done": s.burn_in_done(c.channel_id),
                        "config": cfg, "doubt": {k: judged[k] for k in ("value", "low", "high", "wrong")} if judged else None,
                        "rows": [{"id": o.id, "age_s": round((self.clock.mono_ns() - o.mono_ns) / 1e9, 1),
                                  "value": o.value, "raw": o.raw, "error": o.error, "quality": o.quality.value,
                                  "flags": s.flag_details(o.id)} for o in rows]})
            return {"boot_id": e.boot_id, "session_id": e.session_id, "clock_ok": e.clock_ok, "channels": out}

    def compare(self, question: str) -> dict:
        """The same model and the same readings, once on its own and once through our checks.

        The unchecked half goes to signed-in staff only, and the page marks it as unchecked.
        """
        if not self.providers:
            raise NoModel
        # Our own model only ever saw checked evidence in training, so on raw readings it would look
        # worse than it is. A general model makes the fair comparison when there is one.
        provider = next((p for p in self.providers if not p.trained), self.providers[0])
        with self.open() as s:
            e = self.edge(s)
            pack = self._build_pack(s, question, "user", None)
            readings = raw_telemetry(s, e.inventory, self.policy, self.clock.boot_id, self.clock.mono_ns(),
                                     int(self.policy.rules.trend.window_s))
            request = direct_request(question, readings, self.policy, s.profile(self.policy.default_profile))
        started = time.perf_counter()
        raw = provider.generate(request)
        direct_ms = (time.perf_counter() - started) * 1000
        try:
            said = [{"type": c.type, "text": c.text} for c in CopilotResponse.model_validate_json(raw.text).claims]
        except ValidationError:
            said = [{"type": None, "text": raw.text[:1500]}]
        ours = pipeline.run(provider, pack, e.inventory, self.policy)
        template = self.template.generate(LLMRequest(pack=pack))
        shown = ours.result if ours.note is None else gate(template.text, pack, e.inventory, self.policy)
        return {
            "question": question, "origin": pack.origin, "model": raw.model, "canned": provider.name == "scripted",
            "direct": {"claims": said, "latency_ms": round(direct_ms)},
            "ours": {"claims": [c.model_dump() for c in ordered(shown)], "note": ours.note,
                     "latency_ms": round(ours.latency_ms),
                     "held_back": [{"rule": d.rule, "detail": d.detail, "said": d.claim.text if d.claim else None}
                                   for d in ours.result.decisions if d.status == "reject"]},
        }

    # ------------------------------------------------------------------ profile

    def profile(self) -> Profile:
        with self.open() as s:
            return s.profile(self.policy.default_profile)

    def save_profile(self, p: Profile) -> Profile:
        known = {a.requires for a in self.policy.actions.actions.values() if a.requires}
        unknown = set(p.equipment) - known
        if unknown:
            raise ValueError(f"unknown equipment: {', '.join(sorted(unknown))}")
        with self.open() as s:
            s.save_profile(p)
        return p

    def auto(self) -> bool:
        with self.open() as s:
            return s.auto_since() is not None

    def set_auto(self, on: bool) -> bool:
        """The tenant's standing yes, for the range they saved. Only their own screen can give it (DESIGN.md, rule 12)."""
        with self.open() as s:
            if on != (s.auto_since() is not None):
                s.set_auto(on)
        return on

    def equipment_choices(self) -> list[str]:
        return sorted({a.requires for a in self.policy.actions.actions.values() if a.requires})

    # ------------------------------------------------- explanations nobody asked for

    def watch_events(self) -> None:
        """Explain a new condition without being asked, at most once per zone per `min_gap_s`."""
        s = self.open()                  # kept open: with many homes, opening one every second would keep the server busy
        last, explained = s.last_event_id(), {}
        while not self._stop.wait(1.0):
            try:
                fresh = s.events_after(last)
                if not fresh:
                    continue
                gas = any(a.kind == "GAS_RESPONSE_ELEVATED" and a.state == "active" for a in s.open_alerts())
                inventory = self.edge(s).inventory
                for ev in fresh:
                    last = ev["id"]
                    gap = time.monotonic() - explained.get(ev["zone_id"], float("-inf"))
                    if gas or gap < self.policy.rules.auto_explain.min_gap_s:
                        continue
                    explained[ev["zone_id"]] = time.monotonic()
                    self._explain(ev, inventory)
            except Exception:
                log.exception("event watcher")
        s.close()

    def _explain(self, ev: dict, inventory: Inventory) -> None:
        cond = self.policy.rules.conditions[ev["condition_id"]]
        focus = Route(quantities=[b.quantity for b in cond.all], zones=[ev["zone_id"]], zone_named=True,
                      wants_trend=True, trend_optional=True, wants_advice=True)
        zone = inventory.zones[ev["zone_id"]].label
        self.ask(f"{zone} is {ev['label'][0].lower()}{ev['label'][1:]}", asked_from="event", event_id=ev["id"], focus=focus)

    # -------------------------------------------------------------- development

    def inject(self, injections) -> None:
        with self.open() as s:
            inv = self.edge(s).inventory
            targets = [i.target(inv) for i in injections]
            for i, cid in zip(injections, targets):
                if cid is None:
                    raise ValueError(f"This home has no {i.channel_id or i.measurand} sensor.")
                if not registry.can_be_moved(inv.device_of(cid).driver):
                    raise PermissionError(f"{cid} cannot be changed from here")
            for i, cid in zip(injections, targets):
                s.add_injection(cid, i.kind, i.value, i.duration_s)

    def can_be_tried(self) -> bool:
        """Every room follows when somebody tries another temperature or humidity."""
        with self.open() as s:
            inv = self.edge(s).inventory
            return self.simulated() and all(registry.can_be_moved(d.driver) for d in inv.devices for c in d.channels
                                            if c.measurand in ("air_temperature", "relative_humidity"))

    def hold(self, quantity: str, value: float | None, duration_s: float) -> None:
        """Move every simulated sensor of one kind to a value. None lets the room go back to its own."""
        self._simulated_channels(quantity, "release" if value is None else "hold", value, duration_s)

    def _simulated_channels(self, quantity: str, kind: str, value: float | None, duration_s: float) -> None:
        if not self.simulated():
            raise PermissionError("this home shows real sensors")
        with self.open() as s:
            for c in self.edge(s).inventory.channels:
                if quantity in (c.measurand, "all"):
                    s.add_injection(c.channel_id, kind, value, duration_s)

    def held(self, hold_s: float) -> dict[str, float | None]:
        """What somebody chose in this simulated home, while it lasts."""
        out = {"air_temperature": None, "relative_humidity": None}
        since = (datetime.fromisoformat(utc_now()) - timedelta(seconds=hold_s)).isoformat(timespec="milliseconds")
        with self.open() as s:
            kinds = {c.channel_id: c.measurand for c in self.edge(s).inventory.channels}
            for row in s.injections_since(since):
                if row["kind"] in ("hold", "release") and kinds.get(row["channel_id"]) in out:
                    out[kinds[row["channel_id"]]] = row["value"]
        return out
