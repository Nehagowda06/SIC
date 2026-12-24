"""Everything the api does, without HTTP. Routes in app.py only translate."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from copilot import settings
from pydantic import ValidationError

from copilot.contracts import CopilotResponse, EvidencePack, GateResult, Inventory, Origin, Profile, Quality
from copilot.evidence import ChannelNow, PackBuilder, Route, channel_now, measurable
from copilot.gate import gate, ordered
from copilot.evidence.telemetry import raw_telemetry
from copilot.llm import LLMProvider, LLMRequest, TemplateProvider, pipeline
from copilot.llm.baseline import direct_request
from copilot.llm.prompt import build_request
from copilot.policy import Policy
from copilot.policy.hazard import reported_smell_text
from copilot.policy.text import unit_label
from copilot.store import ApiStore, Clock

from . import home, photos

log = logging.getLogger("copilot.api")

EDGE_SILENT_S = 5.0


class NoModel(RuntimeError):
    """Only the built-in template answers are available, so there is nothing to compare."""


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
    def __init__(self, db: str, policy: Policy, provider: LLMProvider, clock=None):
        self.db, self.policy, self.provider = db, policy, provider
        self.clock = clock or Clock()
        self.template = TemplateProvider(policy)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="llm")
        self._pending: set[int] = set()
        self._inventories: dict[str, Inventory] = {}
        self._stop = threading.Event()
        self.photo_dir = Path(db).parent / "photos"
        with self.open() as s:
            s.init_schema()

    def open(self) -> ApiStore:
        return ApiStore(self.db)

    def close(self) -> None:
        self._stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    # --------------------------------------------------------------------- edge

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
        return [channel_now(s, c, d.zone_id, self.clock.boot_id, now)
                for d in e.inventory.devices for c in d.channels]

    # -------------------------------------------------------------------- state

    def health(self) -> dict:
        with self.open() as s:
            try:
                e = self.edge(s)
            except EdgeNotReady:
                return {"edge": "never_started", "photos": self.photo_mode, **self._provider_view()}
            gas = any(c.hazard for c in e.inventory.channels)
            down = not e.running or any(a.kind == "GAS_MONITORING_UNAVAILABLE" for a in s.open_alerts())
            return {
                "edge": "running" if e.running else "silent",
                "heartbeat_age_s": e.heartbeat_age_s,
                "clock_ok": e.clock_ok,
                **self._provider_view(),
                "photos": self.photo_mode,
                "gas_monitoring": "not_installed" if not gas else "unavailable" if down else "watching",
                "session_id": e.session_id,
            }

    def _provider_view(self) -> dict:
        return {"provider": self.provider.name, "hosted": self.provider.hosted}

    @property
    def photo_mode(self) -> str:
        """`ask_first` means a photo would leave this network, so the person must agree each time."""
        if not self.provider.sees_images:
            return "off"
        if self.provider.hosted:
            return "ask_first" if settings.flag("COPILOT_HOSTED_PHOTOS") else "off"
        return "local"

    def home(self) -> dict:
        """The resident monitor's whole world."""
        with self.open() as s:
            e = self.edge(s)
            channels = self._channels(s, e)
            alerts = s.open_alerts("resident")
            profile = s.profile(self.policy.default_profile)
            return {
                "origin": self._origin(channels),
                "rooms": home.rooms(e.inventory, channels, self.policy, profile, alerts),
                "range": profile.model_dump(exclude={"equipment"}),
                "alerts": [{"id": a.id, "active": a.state == "active", "text": a.text, "raised_utc": a.raised_utc,
                            "cleared_utc": a.cleared_utc, "seen": a.acked_utc is not None}
                           for a in alerts if a.kind == "GAS_RESPONSE_ELEVATED"],
                "latest_event_ask": s.latest_ask_id("event"),
            }

    def home_history(self, window_s: int, step_s: int) -> dict:
        with self.open() as s:
            return home.history(s, self.edge(s).inventory, self.clock, window_s, step_s)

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
                "alerts": [a.model_dump() for a in s.open_alerts("staff")],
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
        ch, shown = c.channel, c.current or c.last_good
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
        }

    def _note(self, quantity: str) -> str | None:
        q = self.policy.lexicon.quantities.get(quantity)
        return q.note if q else None

    def series(self, channel_id: str, window_s: int, points: int = 240) -> dict:
        with self.open() as s:
            e = self.edge(s)
            ch = e.inventory.channel(channel_id)
            now = self.clock.mono_ns()
            newest = s.recent(channel_id, self.clock.boot_id, 1)
            if not newest:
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
                "can": [lex.quantities[q].label for q in lex.quantities if q in can],
                "cannot": [
                    {"label": q.label, "reason": q.unavailable_reason}
                    for qid, q in lex.quantities.items() if qid not in can and q.unavailable_reason],
            }

    # ---------------------------------------------------------------- questions

    def _build_pack(self, s: ApiStore, question: str, trigger: str, focus: Route | None,
                    photo: str | None = None) -> EvidencePack:
        e = self.edge(s)
        builder = PackBuilder(
            s, e.inventory, self.policy, s.profile(self.policy.default_profile),
            boot_id=self.clock.boot_id, now_ns=self.clock.mono_ns(), now_utc=self.clock.utc(), clock_ok=e.clock_ok)
        return builder.build(question, trigger=trigger, focus=focus, photo=photo)

    def ask(self, question: str, *, asked_from: str, event_id: int | None = None, focus: Route | None = None,
            snapshot_id: int | None = None) -> int:
        """Answer at once from the template. A model's answer replaces it when it is ready."""
        trigger = "event" if asked_from == "event" else "user"
        images: list[bytes] = []
        with self.open() as s:
            started = time.perf_counter()
            photo = None
            if snapshot_id is not None:
                shot = s.snapshot(snapshot_id)
                if shot is None:
                    raise ValueError("There is no such photo.")
                photo = "unseen"
                if self.photo_mode != "off":
                    photo, images = "attached", [Path(shot["path"]).read_bytes()]
            pack = self._build_pack(s, question, trigger, focus, photo)
            inventory = self.edge(s).inventory
            ask_id = s.add_ask(trigger, question, asked_from, event_id)
            raw = self.template.generate(LLMRequest(pack=pack))
            result = gate(raw.text, pack, inventory, self.policy)
            s.add_response(ask_id=ask_id, provider="template", model=raw.model, is_fallback=False,
                           fallback_note=None, pack=pack, raw_output=raw.text, gate=result,
                           latency_ms=(time.perf_counter() - started) * 1000)
        if self.provider.name != "template":
            self._pending.add(ask_id)
            self._pool.submit(self._ask_model, ask_id, pack, inventory, result, images)
        return ask_id

    def _ask_model(self, ask_id: int, pack: EvidencePack, inventory: Inventory, template: GateResult,
                   images: list[bytes]) -> None:
        try:
            started = time.perf_counter()
            try:
                out = pipeline.run(self.provider, pack, inventory, self.policy, images)
            except Exception as e:
                log.warning("the model gave no answer: %s: %s", type(e).__name__, e)
                out = pipeline.Outcome(template, "", self.provider.name, 1, False,
                                       (time.perf_counter() - started) * 1000, "The model gave no answer.")
            with self.open() as s:
                s.add_response(ask_id=ask_id, provider=self.provider.name, model=out.model,
                               is_fallback=out.note is not None, fallback_note=out.note, pack=pack,
                               raw_output=out.raw_text, gate=out.result, latency_ms=out.latency_ms,
                               attempts=out.attempts, first_pass_ok=out.first_pass_ok)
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
        return reported_smell_text(self.edge(s).inventory.emergency_number) if pack.smell_reported else None

    def resident_answer(self, ask_id: int) -> dict | None:
        """The same gated claims, with where each comes from in plain words."""
        with self.open() as s:
            r = s.latest_response(ask_id)
            if r is None or r["asked_from"] == "dashboard":
                return None
            pack: EvidencePack = r["pack"]
            return {
                "ask_id": ask_id, "question": r["question"], "trigger": r["trigger"], "origin": pack.origin,
                "pending": ask_id in self._pending, "standard_answer": r["is_fallback"],
                "urgent": self._urgent(s, pack), "gas_alert_active": pack.gas_alert_active,
                # After a report of a gas smell, only the safety steps: a quiet sensor
                # must not talk anyone out of leaving.
                "claims": [] if pack.smell_reported else [
                    {"type": c.type, "text": c.text, "note": c.note, "caveats": c.caveats,
                     "basis": list(dict.fromkeys(home.basis(pack.get(h)) for h in c.evidence))}
                    for c in ordered(self._shown(s, r))],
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
                                and d.rule == "G9" and d.claim.type not in ("unavailable", "visual")),
                "gas_alert_active": pack.gas_alert_active,
                "urgent": self._urgent(s, pack),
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
            return {"alerts": [a.model_dump() | {"seen": seen.get(a.id, {})} for a in s.alerts()],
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
                 "is_fallback": r["is_fallback"], "first_pass_ok": r["first_pass_ok"], "attempts": r["attempts"],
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
            request = build_request(r["pack"], self.policy)
            return {
                "response_id": response_id, "question": r["question"], "provider": r["provider"], "model": r["model"],
                "attempts": r["attempts"], "first_pass_ok": r["first_pass_ok"], "latency_ms": round(r["latency_ms"], 1),
                "note": r["fallback_note"], "origin": r["pack"].origin,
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
                    rows = s.recent(c.channel_id, self.clock.boot_id, 30)
                    cfg = c.model_dump()
                    out.append({
                        "device_id": d.device_id, "model": d.model, "driver": d.driver, "bus": d.bus,
                        "interval_s": d.interval_s, "timeout_s": d.timeout_s, "zone": e.inventory.zones[d.zone_id].label,
                        "calibration_values": s.calibration(c.channel_id), "burn_in_done": s.burn_in_done(c.channel_id),
                        "config": cfg,
                        "rows": [{"id": o.id, "age_s": round((self.clock.mono_ns() - o.mono_ns) / 1e9, 1),
                                  "value": o.value, "raw": o.raw, "error": o.error, "quality": o.quality.value,
                                  "flags": s.flag_details(o.id)} for o in rows]})
            return {"boot_id": e.boot_id, "session_id": e.session_id, "clock_ok": e.clock_ok, "channels": out}

    def compare(self, question: str) -> dict:
        """The same model and the same readings, once on its own and once through our checks.

        The unchecked half goes to signed-in staff only, and the page marks it as unchecked.
        """
        if self.provider.name == "template":
            raise NoModel
        with self.open() as s:
            e = self.edge(s)
            pack = self._build_pack(s, question, "user", None)
            readings = raw_telemetry(s, e.inventory, self.policy, self.clock.boot_id, self.clock.mono_ns(),
                                     int(self.policy.rules.trend.window_s))
            request = direct_request(question, readings, self.policy, s.profile(self.policy.default_profile))
        started = time.perf_counter()
        raw = self.provider.generate(request)
        direct_ms = (time.perf_counter() - started) * 1000
        try:
            said = [{"type": c.type, "text": c.text} for c in CopilotResponse.model_validate_json(raw.text).claims]
        except ValidationError:
            said = [{"type": None, "text": raw.text[:1500]}]
        ours = pipeline.run(self.provider, pack, e.inventory, self.policy)
        template = self.template.generate(LLMRequest(pack=pack))
        shown = ours.result if ours.note is None else gate(template.text, pack, e.inventory, self.policy)
        return {
            "question": question, "origin": pack.origin, "model": raw.model, "canned": self.provider.name == "scripted",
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

    def equipment_choices(self) -> list[str]:
        return sorted({a.requires for a in self.policy.actions.actions.values() if a.requires})

    # ------------------------------------------------- explanations nobody asked for

    def watch_events(self) -> None:
        """Explain a new condition without being asked, at most once per zone per `min_gap_s`."""
        with self.open() as s:
            last = s.last_event_id()
        explained: dict[str, float] = {}
        while not self._stop.wait(1.0):
            try:
                with self.open() as s:
                    fresh = s.events_after(last)
                    gas = any(a.kind == "GAS_RESPONSE_ELEVATED" and a.state == "active" for a in s.open_alerts())
                    inventory = self.edge(s).inventory if fresh else None
                for ev in fresh:
                    last = ev["id"]
                    gap = time.monotonic() - explained.get(ev["zone_id"], float("-inf"))
                    if gas or gap < self.policy.rules.auto_explain.min_gap_s:
                        continue
                    explained[ev["zone_id"]] = time.monotonic()
                    self._explain(ev, inventory)
            except Exception:
                log.exception("event watcher")

    def _explain(self, ev: dict, inventory: Inventory) -> None:
        cond = self.policy.rules.conditions[ev["condition_id"]]
        focus = Route(quantities=[b.quantity for b in cond.all], zones=[ev["zone_id"]], zone_named=True,
                      wants_trend=True, trend_optional=True, wants_advice=True)
        zone = inventory.zones[ev["zone_id"]].label
        self.ask(f"{zone} is {ev['label'][0].lower()}{ev['label'][1:]}", asked_from="event", event_id=ev["id"], focus=focus)

    # -------------------------------------------------------------- development

    def inject(self, injections) -> None:
        from copilot.sensors import registry

        with self.open() as s:
            inv = self.edge(s).inventory
            for i in injections:
                try:
                    device = inv.device_of(i.channel_id)
                except KeyError:
                    raise ValueError(f"no channel {i.channel_id!r} in this installation") from None
                if registry.origin_of(device.driver) is not Origin.SIM:
                    raise PermissionError(f"{i.channel_id} is not simulated")
            for i in injections:
                s.add_injection(i.channel_id, i.kind, i.value, i.duration_s)
