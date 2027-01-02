"""Room temperature control, and on/off switches. A person decides, each time or once with Auto; this does the switching.

Rules it never breaks (DESIGN.md section 3):
  - while gas is suspected, by a sensor or by a person, it sends no command at all,
    not even "off", because any switch can spark;
  - without a fresh, good temperature it switches off instead of guessing.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal

from copilot.contracts import ControlConfig, Profile, SwitchConfig
from copilot.policy.needs import NO_HELP, SWITCH_HELPS, liked
from copilot.store import EdgeStore, utc_now

from .auto import Auto, Reading

log = logging.getLogger("copilot.edge")

Doing = Literal["cool", "heat", "off"]
RETRY_S = 30.0
SMELL_HOLD = timedelta(minutes=30)       # after a person reports a smell, or until the manager closes the report
RESEND_S = 600.0       # say it again now and then, in case the equipment missed it

GAS = "Nothing is switched while gas or smoke is suspected."
UNKNOWN = "The temperature here is not known, so it is switched off."
NO_ANSWER = "The equipment did not answer."
HELPED_C = 0.5         # a room that moved this far is being helped
NEAR_C = 2.0           # this close to the goal, equipment may rightly do no more than hold the room there


@dataclass(frozen=True)
class Status:
    doing: Literal["cooling", "heating", "idle", "off", "held", "failed"]
    target_c: float | None
    temp_c: float | None
    reason: str | None = None


@dataclass
class _Try:
    """How long equipment has run, and how far the room moved the right way in that time. Pauses do not count."""

    doing: str
    at: float               # when it last started, or stopped
    then: float             # the temperature when it last started
    on: bool = True
    now: float = 0.0        # moved since it last started
    ran: float = 0.0        # the same two, for the times before
    moved: float = 0.0

    def ran_by(self, now_s: float) -> float:
        return self.ran + (now_s - self.at if self.on else 0.0)


class Thermostat:
    def __init__(self, config: ControlConfig, driver):
        self.config, self.driver = config, driver
        self.status: Status | None = None
        self._sent: Doing | None = None        # None: we have never told it anything
        self._sent_at = self._started_at = float("-inf")
        self._failed_at = float("-inf")
        self._try: _Try | None = None

    def update(self, target: float | None, temp: float | None, gas: bool, now_s: float, why: str | None = None) -> Status | None:
        """Call about once a second. Returns the new status when it changed, else None. `why` comes from Auto."""
        new = self._decide(target, temp, gas, now_s)
        if not self._helps(new, now_s):
            new = replace(new, reason=NO_HELP)
        elif why and new.reason is None:
            new = replace(new, reason=why)
        known = self.status
        changed = known is None or (new.doing, new.target_c, new.reason) != (known.doing, known.target_c, known.reason)
        self.status = new
        return new if changed else None

    def _helps(self, s: Status, now_s: float) -> bool:
        """Did the room follow? Only the temperature can tell: equipment that hums may still do nothing."""
        within, t = self.config.helps_within_s, self._try
        if s.doing not in ("cooling", "heating") or s.temp_c is None:
            if t and t.on:                      # a pause. Auto makes short ones while it doubts a reading.
                t.on, t.ran, t.moved, t.at = False, t.ran_by(now_s), t.moved + t.now, now_s
            elif t and now_s - t.at >= within:
                self._try = None
            return True
        if abs(s.temp_c - s.target_c) <= NEAR_C:
            self._try = None
            return True
        if t is None or t.doing != s.doing:
            t = self._try = _Try(s.doing, now_s, s.temp_c)
        elif not t.on:
            t.on, t.at, t.then = True, now_s, s.temp_c
        t.now = t.then - s.temp_c if s.doing == "cooling" else s.temp_c - t.then
        if t.moved + t.now >= HELPED_C:
            self._try = _Try(s.doing, now_s, s.temp_c)
            return True
        return t.ran_by(now_s) < within

    def _decide(self, target: float | None, temp: float | None, gas: bool, now_s: float) -> Status:
        if gas:
            return Status("held", target, temp, GAS)
        wanted = self._wanted(target, temp)
        if wanted != "off" and wanted != self._sent and now_s - self._started_at < self.config.min_switch_s:
            wanted = "off"                      # a compressor needs a rest between starts
        due = self._sent != wanted or now_s - self._sent_at >= RESEND_S
        if due and now_s - self._failed_at >= RETRY_S:
            try:
                self.driver.apply(wanted, target)
            except Exception as e:
                log.warning("%s: %s: %s", self.config.control_id, type(e).__name__, e)
                self._failed_at = now_s
            else:
                if wanted != "off" and wanted != self._sent:
                    self._started_at = now_s
                self._sent, self._sent_at, self._failed_at = wanted, now_s, float("-inf")
        if self._failed_at > float("-inf"):
            return Status("failed", target, temp, NO_ANSWER)
        if target is None:
            return Status("off", None, temp)
        if temp is None:
            return Status("idle", target, None, UNKNOWN)
        return Status({"cool": "cooling", "heat": "heating", "off": "idle"}[self._sent], target, temp)

    def _wanted(self, target: float | None, temp: float | None) -> Doing:
        if target is None or temp is None:
            return "off"
        band = self.config.deadband_c
        if "cool" in self.config.can and temp > target + (0 if self._sent == "cool" else band):
            return "cool"
        if "heat" in self.config.can and temp < target - (0 if self._sent == "heat" else band):
            return "heat"
        return "off"


class Switch:
    """A fan or something like it. On or off as a person asked, and left alone while gas is suspected."""

    def __init__(self, config: SwitchConfig, driver):
        self.config, self.driver = config, driver
        self.status: tuple[str, str | None] | None = None      # (on, off, held or failed; why)
        self._sent: bool | None = None
        self._sent_at = self._failed_at = float("-inf")

    def update(self, on: bool, gas: bool, now_s: float, why: str | None = None) -> tuple[str, str | None] | None:
        """Returns the new status when it changed, else None."""
        new, known = self._decide(on, gas, now_s), self.status
        new = new if new[1] or not why else (new[0], why)
        self.status = new
        return new if new != known else None

    def _decide(self, on: bool, gas: bool, now_s: float) -> tuple[str, str | None]:
        if gas:
            return "held", GAS
        if (self._sent != on or now_s - self._sent_at >= RESEND_S) and now_s - self._failed_at >= RETRY_S:
            try:
                self.driver.apply(on)
            except Exception as e:
                log.warning("%s: %s: %s", self.config.switch_id, type(e).__name__, e)
                self._failed_at = now_s
            else:
                self._sent, self._sent_at, self._failed_at = on, now_s, float("-inf")
        if self._failed_at > float("-inf"):
            return "failed", NO_ANSWER
        return ("on" if self._sent else "off"), None


class ClimateWorker(threading.Thread):
    """Runs the thermostats and switches in their own thread, so equipment that hangs cannot delay an alert."""

    def __init__(self, thermostats: list[Thermostat], *, db: str, session_id: str, clock,
                 temperature: Callable[[str], float | None], gas_alert: Callable[[], bool], stop: threading.Event,
                 switches: list[Switch] = (), trusted: Callable[[str, str], Reading] = lambda zone_id, quantity: Reading(None),
                 profile: Callable[[], Profile] | None = None, planners: dict | None = None, fan_up_to: float | None = None):
        super().__init__(name="climate", daemon=True)
        self.thermostats, self.switches = thermostats, list(switches)
        self._db, self._session_id, self._clock = db, session_id, clock
        self._temperature, self._gas_alert, self._halt = temperature, gas_alert, stop
        self._trusted, self._profile, self._auto = trusted, profile, Auto()
        self._fan_up_to = fan_up_to                            # no fan above this temperature (rules.yaml, extreme)
        self._planners = planners or {}                        # control -> its planner (edge/ahead.py), for simulated equipment only
        self._planned: set[str] | None = None                  # controls whose plan is in the database. None: not looked yet

    def run(self) -> None:
        with EdgeStore(self._db) as store:
            while not self._halt.wait(1.0):
                try:
                    self.step(store)
                except sqlite3.Error as e:
                    log.error("temperature control: %s", e)
        self.finish()

    def step(self, store: EdgeStore) -> None:
        targets = store.setpoints()
        since = datetime.fromisoformat(utc_now()) - SMELL_HOLD
        smell = store.open_smell_report(since.isoformat(timespec="milliseconds")) is not None
        hands = store.by_hand() if self._profile else None      # None: Auto is off
        for t in self.thermostats:
            c, target, why = t.config, targets.get(t.config.zone_id), None
            if hands is not None and c.zone_id not in hands:
                follows = t.status is None or t.status.reason != NO_HELP
                reading, profile = self._trusted(c.zone_id, "air_temperature"), self._profile()
                target, why = self._ahead(c, reading, profile, t) or self._auto.temperature(c, reading, profile, follows)
            else:
                self._rest(c, t)
                self._auto.forget(c.control_id)
            # Asked for each control, as late as possible: an alert may start at any moment.
            gas = smell or self._gas_alert()
            new = t.update(target, self._temperature(c.channel_id), gas, self._clock.mono_ns() / 1e9, why)
            if new is not None:
                log.info("%s: %s (target %s)", c.control_id, new.doing, new.target_c)
                store.log_climate(control_id=c.control_id, zone_id=c.zone_id, doing=new.doing, target_c=new.target_c,
                                  temp_c=new.temp_c, reason=new.reason, session_id=self._session_id,
                                  ts_utc=self._clock.utc())
        self._show_plans(store)
        wishes = store.switch_wishes() if self.switches else {}
        for w in self.switches:
            on, why = wishes.get(w.config.switch_id, False), None
            if hands is not None and w.config.switch_id not in hands:
                on, why = self._auto.switch(w.config, self._trusted(w.config.zone_id, SWITCH_HELPS[w.config.kind][0]), self._profile(), self._fan_up_to)
            else:
                self._auto.forget(w.config.switch_id)
            new = w.update(on, smell or self._gas_alert(), self._clock.mono_ns() / 1e9, why)
            if new is not None:
                log.info("%s: %s", w.config.switch_id, new[0])
                store.log_switch(switch_id=w.config.switch_id, zone_id=w.config.zone_id, doing=new[0], wanted=on,
                                 reason=new[1], session_id=self._session_id, ts_utc=self._clock.utc())

    def _ahead(self, c: ControlConfig, reading: Reading, profile: Profile, t: Thermostat) -> tuple[float | None, str] | None:
        """What a plan says for now. None: Auto decides as always, because there is no plan here, or the reading is doubted."""
        planner = self._planners.get(c.control_id)
        if planner is None:
            return None
        planner.watch(self._temperature(c.channel_id), t.status and t.status.doing, liked("air_temperature", profile))
        if reading.doubted or reading.value is None:
            return None
        found = planner.now(reading.value)
        if found is not None:
            self._auto.forget(c.control_id)
        return found

    def _rest(self, c: ControlConfig, t: Thermostat) -> None:
        """Auto is off here, or a person set this room. The planner goes on learning, and plans nothing."""
        if c.control_id in self._planners:
            self._planners[c.control_id].watch(self._temperature(c.channel_id), t.status and t.status.doing, None)

    def _show_plans(self, store: EdgeStore) -> None:
        for c in (t.config for t in self.thermostats if t.config.control_id in self._planners):
            planner = self._planners[c.control_id]
            if self._planned is None or (c.control_id in self._planned and not planner.planning):
                store.drop_plan(c.control_id)
                self._planned = (self._planned or set()) - {c.control_id}
            if (news := planner.news()) is not None:
                store.keep_plan(control_id=c.control_id, zone_id=c.zone_id, plan=news, session_id=self._session_id, ts_utc=self._clock.utc())
                self._planned.add(c.control_id)

    def acting_on(self, zone_id: str, quantity: str) -> int:
        """1 or -1 while equipment here should raise or lower this quantity, else 0. Our own network wants to know."""
        for t in self.thermostats:
            doing = t.status.doing if t.config.zone_id == zone_id and t.status else None
            if quantity == "air_temperature" and doing in ("cooling", "heating"):
                return 1 if doing == "heating" else -1
        for w in self.switches:
            helps, side = SWITCH_HELPS[w.config.kind]
            if helps == quantity == "relative_humidity" and w.config.zone_id == zone_id and w.status and w.status[0] == "on":
                return -1 if side == "above" else 1
        return 0

    def finish(self) -> None:
        """Nobody watches the temperature after this process ends, so leave everything off."""
        for t in self.thermostats:
            try:
                if not self._gas_alert():
                    t.driver.apply("off", None)
                t.driver.close()
            except Exception:
                log.exception("%s: could not switch off", t.config.control_id)
        for w in self.switches:
            try:
                if not self._gas_alert():
                    w.driver.apply(False)
                w.driver.close()
            except Exception:
                log.exception("%s: could not switch off", w.config.switch_id)
