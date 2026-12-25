"""Room temperature control. A person sets a target; this decides when to switch.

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
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from copilot.contracts import ControlConfig
from copilot.store import EdgeStore, utc_now

log = logging.getLogger("copilot.edge")

Doing = Literal["cool", "heat", "off"]
RETRY_S = 30.0
SMELL_HOLD = timedelta(minutes=30)       # after a person reports a smell, or until the manager closes the report
RESEND_S = 600.0       # say it again now and then, in case the equipment missed it

GAS = "Nothing is switched while gas or smoke is suspected."
UNKNOWN = "The temperature here is not known, so it is switched off."
NO_ANSWER = "The equipment did not answer."


@dataclass(frozen=True)
class Status:
    doing: Literal["cooling", "heating", "idle", "off", "held", "failed"]
    target_c: float | None
    temp_c: float | None
    reason: str | None = None


class Thermostat:
    def __init__(self, config: ControlConfig, driver):
        self.config, self.driver = config, driver
        self.status: Status | None = None
        self._sent: Doing | None = None        # None: we have never told it anything
        self._sent_at = self._started_at = float("-inf")
        self._failed_at = float("-inf")

    def update(self, target: float | None, temp: float | None, gas: bool, now_s: float) -> Status | None:
        """Call about once a second. Returns the new status when it changed, else None."""
        new = self._decide(target, temp, gas, now_s)
        known = self.status
        changed = known is None or (new.doing, new.target_c, new.reason) != (known.doing, known.target_c, known.reason)
        self.status = new
        return new if changed else None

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


class ClimateWorker(threading.Thread):
    """Runs the thermostats in their own thread, so equipment that hangs cannot delay an alert."""

    def __init__(self, thermostats: list[Thermostat], *, db: str, session_id: str, clock,
                 temperature: Callable[[str], float | None], gas_alert: Callable[[], bool], stop: threading.Event):
        super().__init__(name="climate", daemon=True)
        self.thermostats = thermostats
        self._db, self._session_id, self._clock = db, session_id, clock
        self._temperature, self._gas_alert, self._halt = temperature, gas_alert, stop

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
        for t in self.thermostats:
            c = t.config
            # Asked for each control, as late as possible: an alert may start at any moment.
            gas = smell or self._gas_alert()
            new = t.update(targets.get(c.zone_id), self._temperature(c.channel_id), gas, self._clock.mono_ns() / 1e9)
            if new is not None:
                log.info("%s: %s (target %s)", c.control_id, new.doing, new.target_c)
                store.log_climate(control_id=c.control_id, zone_id=c.zone_id, doing=new.doing, target_c=new.target_c,
                                  temp_c=new.temp_c, reason=new.reason, session_id=self._session_id,
                                  ts_utc=self._clock.utc())

    def finish(self) -> None:
        """Nobody watches the temperature after this process ends, so leave everything off."""
        for t in self.thermostats:
            try:
                if not self._gas_alert():
                    t.driver.apply("off", None)
                t.driver.close()
            except Exception:
                log.exception("%s: could not switch off", t.config.control_id)
