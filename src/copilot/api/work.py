"""Looks after every home by itself: finds a fault, investigates it, proposes the work, and checks afterwards if it helped.

What the app does alone is reading and writing its own list. It never repairs, switches or sets anything: a work order asks a
person, and a person in the dashboard approves it. A language model on our own machine may put the findings into sentences
afterwards, in a thread of its own. It changes no cause, no step and no date, and nothing waits for it. While gas is suspected in a home nobody is sent there.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta

from copilot.contracts import Investigation, ManualNote
from copilot.gate.findings import built_in
from copilot.llm.findings import word, writers
from copilot.store import ApiStore, utc_now

from . import air_units, cameras, engineer, meters, sounds, wear
from .building import Building, Home
from .investigate import Case, investigate
from .service import EdgeNotReady, Service

log = logging.getLogger("copilot.api")

LOOK_S = 20.0
LASTS_LOOKS = 2                  # a fault that is gone at the next look needs no work
CHECK_AFTER_S = 300.0            # how long after a repair the app looks whether it helped
WRITE_S, NO_ANSWER_S = 5.0, 60.0                     # how often it looks for an order to put into words, and its rest after a silent model
OPEN = ("proposed", "approved")
WHOLE_HOME = ("edge_stopped", "board_silent")        # while one of these holds, nothing is known about the other faults
SURE = {"likely": "Most likely cause", "possible": "Possible cause", "open": "The evidence does not favour one cause. First thing to check"}


class Refused(RuntimeError):
    """This may not be done now, and the text says why."""


def place(fault: dict) -> str:
    return f"{fault['kind']}:{fault['channel_id'] or fault['equipment_id'] or ''}"


def _after(ts_utc: str, seconds: float) -> str:
    return (datetime.fromisoformat(ts_utc) + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


class Caretaker:
    def __init__(self, building: Building):
        self.building = building
        self._seen: dict[tuple[str, str], int] = {}       # (database, place) -> looks in a row
        self._stop, self._threads = threading.Event(), []

    def start(self) -> None:
        self._threads = [threading.Thread(target=run, name=name, daemon=True) for name, run in (("caretaker", self._run), ("work-writer", self._write))]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(LOOK_S):
            started = time.monotonic()
            try:
                self.look()
            except Exception:
                log.exception("caretaker")
            self._stop.wait(5 * (time.monotonic() - started))      # on a slow machine, never more than a sixth of the time

    def _write(self) -> None:
        wait = WRITE_S
        while not self._stop.wait(wait):
            try:
                wait = NO_ANSWER_S if self.write() is False else WRITE_S
            except Exception:
                log.exception("putting findings into words")
                wait = NO_ANSWER_S

    def write(self) -> bool | None:
        """Lets a model word one order. None: there is nothing to do. False: no model answered, so it is tried again later."""
        for home in self.building.homes.values():
            service = home.service
            models = writers(service.providers)
            if not models:
                continue
            with service.open() as s:
                order = s.unworded_order()
            plan = service.policy.causes.faults.get(order["kind"]) if order else None
            if plan is None:
                continue
            out = word(models, Investigation.model_validate_json(order["found"]), plan, service.policy)
            if not out.attempts:
                return False
            with service.open() as s:
                s.add_work_words(order["id"], words=out.wording.model_dump_json(), provider=out.provider, model=out.model, raw=out.raw_text,
                                 attempts=out.attempts, first_pass_ok=out.first_pass_ok, latency_ms=out.latency_ms)
            return True
        return None

    # --------------------------------------------------------------- what it does alone

    def look(self) -> None:
        """One round through all homes."""
        for home in self.building.homes.values():
            meters.keep(home.service)
            wear.keep(home.service)
        if self.building.cameras:
            self.building.cameras.keep({h.home_id: h.service for h in self.building.homes.values()})
        if self.building.sounds:
            self.building.sounds.keep({h.home_id: h.service for h in self.building.homes.values()})
        faults = {h.home_id: engineer.faults(h) for h in self.building.homes.values()}
        for home in self.building.homes.values():
            self._home(home, faults)

    def _home(self, home: Home, faults: dict[str, list[dict]]) -> None:
        service, now, found = home.service, utc_now(), faults[home.home_id]
        here = {place(f): f for f in found if f["level"] < 4}
        blind = any(f["kind"] in WHOLE_HOME for f in found)
        with service.open() as s:
            orders = s.work_orders()
            waiting = {o["place"] for o in orders if o["state"] in OPEN or o["state"] == "done" and o["result"] is None
                       or o["state"] == "declined" and now < _after(o["updated_utc"], 3600 * service.policy.causes.due_h[o["level"]])}
            for o in orders:
                if o["kind"] == meters.KIND and o["state"] == "done" and o["result"] is None and not meters.watched_a_day(
                        service, s, service.edge(s).inventory, o["equipment_id"], o["updated_utc"]):
                    continue
                gone = o["place"] not in here and not (blind and o["kind"] not in WHOLE_HOME)
                if o["kind"] == cameras.CHANGED and o["state"] == "proposed" and cameras.another(service.cameras, service.home_id, o["equipment_id"], o["created_utc"]):
                    gone = True                  # that change is over, and what the camera shows now is a new one
                if o["kind"] == sounds.CHANGED and o["state"] == "proposed" and sounds.another(service.sounds, service.home_id, o["equipment_id"], o["created_utc"]):
                    gone = True
                if o["state"] == "proposed" and gone:
                    s.change_work_order(o["id"], ("proposed",), "app", "The app does not see this fault any more.", state="gone")
                elif o["state"] == "done" and o["result"] is None and now >= _after(o["updated_utc"], CHECK_AFTER_S):
                    if gone and self._tried(service, s, o):
                        s.change_work_order(o["id"], ("done",), "app", "Looked again: the fault is gone.", result="fixed")
                    elif o["place"] in here:
                        s.change_work_order(o["id"], ("done",), "app", "Looked again: the fault is still there.", result="still_there")
        for key in [k for k in self._seen if k[0] == service.db and k[1] not in here]:
            del self._seen[key]
        for p, fault in here.items():
            n = self._seen[service.db, p] = self._seen.get((service.db, p), 0) + 1
            if n >= LASTS_LOOKS and not waiting & self._same_visit(service, fault):
                self._propose(home, fault, faults, orders, now)
                waiting.add(p)

    def _same_visit(self, service: Service, fault: dict) -> set[str]:
        """The places that one work order covers: the same fault in the other values of one physical sensor."""
        if fault["channel_id"] is None:
            return {place(fault)}
        with service.open() as s:
            device = service.edge(s).inventory.device_of(fault["channel_id"])
        return {place({**fault, "channel_id": c.channel_id}) for c in device.channels}

    def _tried(self, service: Service, s: ApiStore, order: dict) -> bool:
        """Equipment that is switched off shows no fault, which proves nothing. It must have worked again since the repair:
        until the room was as wanted, or for as long as it may take to help."""
        if order["equipment_id"] is None or order["kind"] == meters.KIND:       # _home waited for a whole day of the meter
            return True
        if order["kind"] in (cameras.CHANGED, cameras.BLIND):
            return cameras.looked_since(service.cameras, service.home_id, order["equipment_id"], order["updated_utc"])
        if order["kind"] == sounds.CHANGED:
            return sounds.looked_since(service.sounds, service.home_id, order["equipment_id"], order["updated_utc"])
        if order["kind"] == wear.KIND:
            return wear.watched_long_enough(service, s, service.edge(s).inventory, order["equipment_id"])
        if order["kind"] == air_units.KIND:
            return air_units.watched_long_enough(service, s, service.edge(s), order["equipment_id"])
        inv = service.edge(s).inventory
        control = next((c for c in inv.controls if c.control_id == order["equipment_id"]), None)
        table, id_, running = ("climate_log", control.zone_id, ("cooling", "heating")) if control else ("switch_log", order["equipment_id"], ("on",))
        began, needs = None, control.helps_within_s if control and order["kind"] == "equipment_no_help" else 0
        for r in s.equipment_log(table, id_, order["updated_utc"]):
            if r["doing"] in running:
                began = began or max(r["ts_utc"], order["updated_utc"])
            elif began and r["doing"] == "idle":
                return True
            else:
                began = None
        return began is not None and utc_now() >= _after(began, needs)

    def _propose(self, home: Home, fault: dict, faults: dict[str, list[dict]], orders: list[dict], now: str) -> None:
        service, config = home.service, home.service.policy.causes
        week = _after(now, -7 * 86400)
        count = 1 + sum(o["place"] == place(fault) and o["created_utc"] >= week for o in orders)
        alike = {h.label: faults[h.home_id] for h in self.building.homes.values()
                 if h is not home and h.service.simulated() == service.simulated()}
        found = investigate(Case(self.building, home, fault, alike, self._repairs(service, fault), count, datetime.fromisoformat(now)))
        if found:
            found.manuals = self._read_up(home, fault, found)
        task = found.causes[0].do if found else fault["steps"][0]
        what = f"{SURE[found.verdict]}: {found.causes[0].label}." if found else "The cause is known, so nothing was investigated."
        with service.open() as s:
            s.add_work_order(place=place(fault), kind=fault["kind"], level=fault["level"], title=fault["title"], where=fault["where"],
                             channel_id=fault["channel_id"], equipment_id=fault["equipment_id"],
                             found=found.model_dump_json() if found else None, task=task,
                             due_utc=_after(now, 3600 * config.due_h[fault["level"]]), text=f"Found and looked into. {what}")

    def _read_up(self, home: Home, fault: dict, found: Investigation) -> list[ManualNote]:
        """What the documents about this equipment say about the two best supported causes. It never changes their order."""
        names = engineer.names(home.service, fault["channel_id"] or fault["equipment_id"])
        plan, notes = home.service.policy.causes.faults[fault["kind"]], []
        for cause in found.causes[:2] if self.building.library and names else ():
            question = plan.causes[cause.cause].manual
            quote = self.building.library.search(question, home.home_id, staff=True, about=names) if question else None
            if quote and quote.good and (quote.manual_id, quote.page) not in {(n.manual_id, n.page) for n in notes}:
                notes.append(ManualNote(manual_id=quote.manual_id, title=quote.title, page=quote.page, text=quote.text, cause=cause.label))
        return notes

    def _repairs(self, service: Service, fault: dict) -> list[dict]:
        """Finished repairs of this kind in all homes, newest first. Simulated homes never teach real ones, or the other way."""
        out = []
        for side in self.building.sides:
            if side.simulated() == service.simulated():
                with side.open() as s:
                    out += [{**o, "same_place": side is service and o["place"] == place(fault)} for o in s.work_orders()
                            if o["kind"] == fault["kind"] and o["result"] and o["cause_found"]]
        return sorted(out, key=lambda o: o["updated_utc"], reverse=True)

    # --------------------------------------------------------------- what a person decides

    def approve(self, home: Home, order_id: int) -> None:
        if home.service.gas_alert():
            raise Refused("Gas or smoke is suspected in this home. Nobody should go there to repair something now.")
        self._change(home, order_id, ("proposed",), "Approved.", state="approved")

    def decline(self, home: Home, order_id: int, note: str) -> None:
        self._change(home, order_id, OPEN, f"Declined. {note}".strip(), state="declined", note=note)

    def done(self, home: Home, order_id: int, cause: str | None, note: str) -> None:
        with home.service.open() as s:
            order = s.work_order(order_id)
        if order is None:
            raise LookupError
        plan = home.service.policy.causes.faults.get(order["kind"])
        if cause is not None and (plan is None or cause not in plan.causes):
            raise ValueError("There is no such cause for this kind of fault.")
        was = f"It was: {plan.causes[cause].label}." if cause else "The cause was not found."
        self._change(home, order_id, ("approved",), f"Done. {was} {note}".strip(), state="done", cause_found=cause, note=note)

    def _change(self, home: Home, order_id: int, was: tuple[str, ...], text: str, **new) -> None:
        with home.service.open() as s:
            if s.work_order(order_id) is None:
                raise LookupError
            if not s.change_work_order(order_id, was, "staff", text, **new):
                raise Refused("This work order was changed in the meantime. Please look at it again.")

    # --------------------------------------------------------------- the page

    def page(self) -> dict:
        homes = []
        for h in self.building.homes.values():
            causes = h.service.policy.causes.faults
            try:
                gas = h.service.gas_alert()
                with h.service.open() as s:
                    orders = s.work_orders()
            except EdgeNotReady:
                gas, orders = False, []
            for o in orders:
                if o["found"] and o["words"] is None and o["kind"] in causes:
                    o["words"] = built_in(Investigation.model_validate(o["found"]), causes[o["kind"]], h.service.policy.wording).model_dump()
                if o["words"]:                   # what the checks stopped belongs on the page AI
                    del o["words"]["decisions"]
                o["causes"] = {k: c.label for k, c in causes[o["kind"]].causes.items()} if o["kind"] in causes else {}
            homes.append({"home_id": h.home_id, "home": h.label, "mode": h.mode, "simulated": h.service.simulated(), "gas": gas, "orders": orders})
        return {"homes": homes, "record": record([o for h in homes for o in h["orders"]]), "check_after_s": CHECK_AFTER_S}


def record(orders: list[dict]) -> dict:
    """How good the investigations were, by what people found and only where the repair then worked."""
    proven = [(Investigation.model_validate(o["found"]), o["cause_found"]) for o in orders
              if o["result"] == "fixed" and o["cause_found"] and o["found"]]
    by = {v: [f.causes[0].cause == c for f, c in proven if f.verdict == v] for v in ("likely", "possible", "open")}
    finished = [o for o in orders if o["result"]]
    return {"finished": len(finished), "fixed": sum(o["result"] == "fixed" for o in finished),
            "first_cause": {v: {"right": sum(x), "of": len(x)} for v, x in by.items()}}


__all__ = ["Caretaker", "Refused", "place", "record"]
