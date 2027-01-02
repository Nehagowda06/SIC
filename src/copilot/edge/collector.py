"""The edge process: read sensors, run the safety path, store everything.

One thread per device reads its driver, so a hung bus stalls only that device.
A single main loop does the rest, always in this order for each reading:
safety first, then storage. A full disk or a locked database cannot stop an alert.
"""

from __future__ import annotations

import logging
import math
import queue
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field

from copilot import controls
from copilot.contracts import (
    DeviceConfig, Flag, FlagDetail, Inventory, Origin, Quality, RawReading, quality_of,
)
from copilot.policy import Policy
from copilot.policy.certainty import ODD, certainty_of
from copilot.quality import ChannelValidator, VALIDATOR_VERSION
from copilot.quality.doubt import Doubt, Track, covers, judge
from copilot.sensors import registry
from copilot.store import Clock, EdgeStore

from .auto import Reading
from .climate import ClimateWorker, Switch, Thermostat
from .events import ConditionTracker
from .outputs import Outputs
from .safety import GAS, WINDOW, Change, HazardMonitor, Sample, hazard_text, unavailable_text

log = logging.getLogger("copilot.edge")


@dataclass
class Delivery:
    device_id: str
    mono_ns: int
    readings: list[RawReading] | None = None
    error: str | None = None


@dataclass
class AlertRecord:
    """An alert as edge knows it. It reaches the database when the database allows."""

    kind: str
    channel_id: str
    zone_id: str
    text: str
    reason: str
    onset_mono_ns: int | None
    raised_mono_ns: int
    raised_utc: str
    samples: list[Sample]
    state: str = "active"
    ended_utc: str | None = None
    id: int | None = None
    dirty: bool = True


@dataclass
class _Latest:
    value: float
    mono_ns: int
    doubted: bool = False        # a check found something odd about it


class DeviceWorker(threading.Thread):
    """Reads one device on its own schedule and hands results to the main loop."""

    def __init__(self, device: DeviceConfig, driver, out: queue.Queue, clock, stop: threading.Event):
        super().__init__(name=f"sensor-{device.device_id}", daemon=True)
        self.device, self.driver = device, driver
        self._out, self._clock, self._halt = out, clock, stop

    def run(self) -> None:
        opened, extra = False, 0
        due = time.monotonic()
        while not self._halt.wait(max(0.0, due - time.monotonic())):
            due = max(due + self.device.interval_s, time.monotonic())
            try:
                if not opened:
                    self.driver.open()
                    opened = True
                result = Delivery(self.device.device_id, 0, readings=self.driver.read())
            except Exception as e:
                log.warning("%s: %s: %s", self.device.device_id, type(e).__name__, e)
                result = Delivery(self.device.device_id, 0, error=f"{type(e).__name__}: {e}")
                if opened:
                    self._close()
                opened = False   # reopen on the next try
            result.mono_ns = self._clock.mono_ns()
            self._out.put(result)
            # Something may be there: the next readings come at once, so the alert need not wait for the usual pace.
            soon = self._confirm_s(result)
            extra = extra + 1 if soon else 0
            if soon and extra < WINDOW:
                due = time.monotonic() + soon
        if opened:
            self._close()

    def _confirm_s(self, d: Delivery) -> float | None:
        alarms = {c.channel_id: c.alarm for c in self.device.channels if c.alarm and c.alarm.confirm_s}
        return min((alarms[r.channel_id].confirm_s for r in d.readings or []
                    if r.channel_id in alarms and r.value is not None and alarms[r.channel_id].past_trigger(r.value)), default=None)

    def _close(self) -> None:
        try:
            self.driver.close()
        except Exception:
            log.exception("%s: close failed", self.device.device_id)


@dataclass
class _Channel:
    device: DeviceConfig
    cfg: object
    origin: Origin
    validator: ChannelValidator
    monitor: HazardMonitor | None
    alerts: dict[str, AlertRecord] = field(default_factory=dict)
    track: Track | None = None                 # what our own network looks at, for temperature and humidity
    doubt: Doubt | None = None
    judged: tuple[float, int] | None = None    # (value, when)


class Edge:
    HEARTBEAT_S = 1.0
    PROFILE_S = 5.0
    CLOCK_S = 10.0
    JUDGE_S = 60.0               # how often each reading is judged...
    JUDGE_SOON_S = 5.0           # ...or this soon when it has moved

    def __init__(self, inventory: Inventory, policy: Policy, db: str, clock=None, outputs: Outputs | None = None):
        self.inv = inventory
        self.policy = policy
        self.clock = clock or Clock()
        self.outputs = outputs or Outputs.from_inventory(inventory)
        self.session_id = uuid.uuid4().hex[:12]
        self.boot_id = self.clock.boot_id

        self.store = EdgeStore(db)
        self.store.init_schema()
        self.inventory_hash = self.store.save_inventory(inventory)
        self.store.close_previous_session(self.session_id, self.clock.utc())

        self._queue: queue.Queue[Delivery] = queue.Queue()
        self._halt = threading.Event()
        self._started_ns = self.clock.mono_ns()
        self._channels: dict[str, _Channel] = {}
        self._drivers: dict[str, object] = {}
        self._last_delivery: dict[str, int] = {}
        for device in inventory.devices:
            self._add_device(device)

        self._records: list[AlertRecord] = []      # alerts not yet fully written
        self._latest: dict[str, _Latest] = {}      # newest valid value per channel
        self._tracker = ConditionTracker(policy.rules)
        self._event_ids: dict[tuple[str, str], int] = {}
        self._profile = self.store.profile(policy.default_profile)
        self._clock_ok = self.clock.synced()
        self._injection_id = self.store.last_injection_id()
        self._due: dict[str, int] = {}
        self._planners: dict = {}
        self.climate = ClimateWorker(
            [self._thermostat(c) for c in inventory.controls], db=db, session_id=self.session_id, clock=self.clock,
            temperature=self._fresh_value, gas_alert=self.gas_alert, stop=self._halt,
            switches=[self._switch(w) for w in inventory.switches], trusted=self.trusted, profile=lambda: self._profile,
            fan_up_to=policy.rules.extreme.fan_up_to_c, planners=self._planners)

    def _thermostat(self, config) -> Thermostat:
        driver, source = controls.create(config), self._channels[config.channel_id]
        if hasattr(driver, "attach"):        # a simulated control moves the simulated sensor in its room
            driver.attach(self._drivers[source.device.device_id])
        elif getattr(driver, "simulated", False) == (source.origin is Origin.LIVE):
            raise ValueError(f"{config.control_id}: simulated equipment must not stand beside a real sensor"
                             if source.origin is Origin.LIVE else
                             f"{config.control_id}: real equipment must not follow a {source.origin.value} temperature")
        if config.plan_ahead:
            from .ahead import Planner, refuse         # only where it is used: it needs numpy
            room = self._drivers[source.device.device_id]
            refuse(config, getattr(driver, "simulated", False), source.origin is Origin.SIM, room)
            self._planners[config.control_id] = Planner(config, room, self.policy.ahead, self._halt)
        return Thermostat(config, driver)

    def _switch(self, config) -> Switch:
        driver = controls.create(config)
        real = {c.origin is Origin.LIVE for c in self._channels.values()}
        if getattr(driver, "simulated", False) in real:
            raise ValueError(f"{config.switch_id}: real and simulated equipment and sensors must not be mixed in one home")
        if hasattr(driver, "attach"):
            driver.attach(lambda channel_id: self._drivers[self._channels[channel_id].device.device_id])
        return Switch(config, driver)

    def gas_alert(self) -> bool:
        return any(GAS in x.alerts for x in list(self._channels.values()))

    def _fresh_value(self, channel_id: str) -> float | None:
        latest, cfg = self._latest.get(channel_id), self._channels[channel_id].cfg
        if latest is None or self.clock.mono_ns() - latest.mono_ns > cfg.stale_after_s * 1e9:
            return None
        return latest.value

    def trusted(self, zone_id: str, quantity: str) -> Reading:
        """The reading Auto may act on. For one that our own network doubts, only the likely range counts. One that is
        stuck or drifting is not good enough."""
        doubt = Reading(None)
        for cid, ch in self._channels.items():
            if ch.device.zone_id != zone_id or ch.cfg.measurand != quantity or ch.monitor is not None:
                continue
            value = self._fresh_value(cid)
            if value is None:
                continue
            d = ch.doubt
            if self._latest[cid].doubted:
                doubt = doubt if doubt.doubted else Reading(None, True)
            elif d and certainty_of(d.low, d.high, d.wrong, ch.cfg.accuracy, ch.cfg.resolution,
                                    self.policy.rules.certainty) == "unsure":
                rule, middle = self.policy.rules.certainty, (d.low + d.high) / 2
                doubt = Reading(None, True, d.low, d.high, middle if d.wrong < rule.try_until else None,
                                middle if d.wrong < rule.keep_until else None)
            else:
                return Reading(value)
        return doubt

    def _judge(self, now: int) -> None:
        """Ask our own network about readings that are due. It only ever adds a judgement, and never changes a reading."""
        for cid, ch in list(self._channels.items()):
            value = self._fresh_value(cid) if ch.track else None
            if value is None:
                ch.doubt = None if ch.track else ch.doubt
                continue
            if ch.judged is not None:
                before, at = ch.judged
                moved = abs(value - before) > max(ch.cfg.accuracy / 2, ch.cfg.resolution)
                if now - at < (self.JUDGE_SOON_S if moved else self.JUDGE_S) * 1e9:
                    continue
            others = [o.track for c, o in self._channels.items() if o.track and o is not ch and o.cfg.measurand == ch.cfg.measurand
                      and o.device.zone_id != ch.device.zone_id and self._fresh_value(c) is not None]
            ch.judged = value, now
            ch.doubt = judge(ch.cfg.measurand, ch.track, others, now / 1e9, ch.cfg.accuracy, ch.cfg.resolution)
            if ch.doubt:
                d = ch.doubt
                self.store.add_doubt(channel_id=cid, boot_id=self.boot_id, mono_ns=now, value=ch.track.now,
                                     low=round(d.low, 3), high=round(d.high, 3), wrong=round(d.wrong, 4))

    def _add_device(self, device: DeviceConfig) -> None:
        origin = registry.origin_of(device.driver)
        # Real sensors have been powered since the Pi booted, and the monotonic
        # clock counts from boot, so restarting this process does not blind them
        # for another warm-up. Simulated ones "power up" now.
        powered_at_s = 0.0 if origin is Origin.LIVE else self._started_ns / 1e9
        for ch in device.channels:
            calibration = self.store.calibration(ch.channel_id)
            ch.calibration_values = calibration or {}
            self._channels[ch.channel_id] = _Channel(
                device, ch, origin,
                ChannelValidator(ch, powered_at_s=powered_at_s,
                                 burn_in_done=self.store.burn_in_done(ch.channel_id),
                                 has_calibration=calibration is not None),
                HazardMonitor(ch) if ch.hazard else None,
                track=Track() if not ch.hazard and ch.accuracy and covers(ch.measurand) else None)
        self._drivers[device.device_id] = registry.create(device)
        self._last_delivery[device.device_id] = self._started_ns

    # ---------------------------------------------------------------- lifecycle

    def run(self) -> None:
        workers = [DeviceWorker(d, self._drivers[d.device_id], self._queue, self.clock, self._halt)
                   for d in self.inv.devices]
        if self.climate.thermostats or self.climate.switches:
            workers.append(self.climate)
        workers += self._planners.values()
        for w in workers:
            w.start()
        log.info("session %s, %d channels, inventory %s", self.session_id, len(self._channels), self.inventory_hash)
        self.tick()
        try:
            while not self._halt.is_set():
                try:
                    self.handle(self._queue.get(timeout=0.2))
                except queue.Empty:
                    pass
                self.tick()
        finally:
            self._halt.set()
            self.outputs.close()
            for w in workers:
                w.join(timeout=1)
            self.store.close()

    def stop(self) -> None:
        self._halt.set()

    # ---------------------------------------------------------- one device read

    def handle(self, d: Delivery) -> None:
        self._last_delivery[d.device_id] = max(d.mono_ns, self._last_delivery[d.device_id])
        device = next(x for x in self.inv.devices if x.device_id == d.device_id)
        by_channel = {r.channel_id: r for r in d.readings or []}
        # Hazard channels first, so nothing else in the batch can delay them.
        for cfg in sorted(device.channels, key=lambda c: not c.hazard):
            r = by_channel.pop(cfg.channel_id, None)
            if r is None:
                r = RawReading(channel_id=cfg.channel_id, value=None,
                               error=d.error or "the driver returned nothing for this channel")
            elif r.value is not None and not math.isfinite(r.value):
                r = RawReading(channel_id=cfg.channel_id, value=None, error=f"the driver returned {r.value}")
            self._reading(self._channels[cfg.channel_id], r, d.mono_ns)
        for extra in by_channel:
            log.warning("%s returned a channel that is not in the inventory: %s", d.device_id, extra)

    def _reading(self, ch: _Channel, r: RawReading, mono_ns: int) -> None:
        sample = None
        if ch.monitor is not None:
            warming = ch.validator.warming(mono_ns / 1e9) is not None
            sample, changes = ch.monitor.on_reading(r.value, mono_ns, warming)
            self._apply(ch, changes, mono_ns)

        try:
            flags = ch.validator.check(r.value, r.error, mono_ns / 1e9, self._clock_ok)
        except Exception:
            log.exception("%s: quality check failed", r.channel_id)
            flags = [FlagDetail(flag=Flag.UNCALIBRATED, detail="quality checks failed to run")]
        good = quality_of(f.flag for f in flags) is not Quality.INVALID
        if good:
            self._latest[r.channel_id] = _Latest(r.value, mono_ns, any(f.flag in ODD for f in flags))
        if ch.track is not None:
            ch.track.add(r.value if good else None, mono_ns / 1e9, self.climate.acting_on(ch.device.zone_id, ch.cfg.measurand))

        try:
            row_id = self.store.add_observation(
                channel_id=r.channel_id, zone_id=ch.device.zone_id, value=r.value, raw=r.raw,
                unit=ch.cfg.unit, error=r.error, ts_utc=self.clock.utc(), mono_ns=mono_ns,
                boot_id=self.boot_id, clock_synced=self._clock_ok, origin=ch.origin,
                session_id=self.session_id, inventory_hash=self.inventory_hash,
                flags=flags, validator_version=VALIDATOR_VERSION)
        except sqlite3.Error as e:
            log.error("reading not stored: %s", e)
        else:
            if sample is not None:
                sample.observation_id = row_id
        self._write_alerts()

    # ------------------------------------------------------------------- alerts

    def _apply(self, ch: _Channel, changes: list[Change], mono_ns: int) -> None:
        zone = self.inv.zones[ch.device.zone_id].label
        for c in changes:
            if c.action == "raise":
                text = hazard_text(zone, self.inv.emergency_number) if c.kind == GAS else unavailable_text(zone)
                if c.kind == GAS:
                    self.outputs.alarm(text)      # before anything touches the disk
                log.warning("%s on %s: %s", c.kind, ch.cfg.channel_id, c.reason)
                record = AlertRecord(c.kind, ch.cfg.channel_id, ch.device.zone_id, text, c.reason,
                                     c.onset_mono_ns, mono_ns, self.clock.utc(), c.samples)
                ch.alerts[c.kind] = record
                self._records.append(record)
            else:
                record = ch.alerts.pop(c.kind, None)
                if record is not None:
                    record.state = "cleared" if c.kind == GAS else "resolved"
                    record.ended_utc = self.clock.utc()
                    record.dirty = True
                    log.info("%s ended on %s", c.kind, ch.cfg.channel_id)
                if c.kind == GAS and not self.gas_alert():
                    self.outputs.quiet()

    def _write_alerts(self) -> None:
        """Write pending alert rows. Anything that fails is tried again on the next tick."""
        for rec in self._records:
            if not rec.dirty:
                continue
            try:
                if rec.id is None:
                    rec.id = self.store.open_alert(
                        kind=rec.kind, channel_id=rec.channel_id, zone_id=rec.zone_id, text=rec.text,
                        reason=rec.reason, boot_id=self.boot_id, session_id=self.session_id,
                        onset_mono_ns=rec.onset_mono_ns, raised_mono_ns=rec.raised_mono_ns,
                        raised_utc=rec.raised_utc,
                        observation_ids=[s.observation_id for s in rec.samples if s.observation_id])
                if rec.state != "active":
                    self.store.set_alert_state(rec.id, rec.state, rec.ended_utc)
                rec.dirty = False
            except sqlite3.Error as e:
                log.error("alert not stored yet: %s", e)
        self._records = [r for r in self._records if r.dirty or r.state == "active"]

    # --------------------------------------------------------------------- tick

    def _every(self, name: str, seconds: float, now_ns: int) -> bool:
        if now_ns < self._due.get(name, 0):
            return False
        self._due[name] = now_ns + int(seconds * 1e9)
        return True

    def tick(self) -> None:
        now = self.clock.mono_ns()
        self._watchdog(now)
        for ch in self._channels.values():
            if ch.monitor is not None:
                warming = ch.validator.warming(now / 1e9) is not None
                self._apply(ch, ch.monitor.on_tick(now, warming), now)
        self._write_alerts()
        try:
            self._housekeeping(now)
        except sqlite3.Error as e:
            log.error("housekeeping: %s", e)

    def _watchdog(self, now: int) -> None:
        """A device that does not answer still leaves a row, because the gap is evidence."""
        for device in self.inv.devices:
            limit = device.interval_s + device.timeout_s
            last = self._last_delivery[device.device_id]
            if now - last > limit * 1e9:
                self.handle(Delivery(device.device_id, now, error=f"no answer within {limit:g} s"))
                # One row per interval for as long as it stays silent.
                self._last_delivery[device.device_id] = now - int(device.timeout_s * 1e9)

    def _housekeeping(self, now: int) -> None:
        if self._every("clock", self.CLOCK_S, now):
            self._clock_ok = self.clock.synced()
        if self._every("heartbeat", self.HEARTBEAT_S, now):
            self.store.heartbeat(self.session_id, self.boot_id, now, self.clock.utc(),
                                 self._clock_ok, self.inventory_hash)
            for extra in (self._judge, self._events):      # useful, but the gas alert must never depend on them
                try:
                    extra(now)
                except sqlite3.Error:
                    raise
                except Exception:
                    log.exception("%s failed; alerts go on", extra.__name__)
        if self._every("profile", self.PROFILE_S, now):
            self._profile = self.store.profile(self.policy.default_profile)
        if self._every("injections", 0.5, now):
            self._inject()

    def _events(self, now: int) -> None:
        for zone_id in self.inv.zones:
            values: dict[str, float] = {}
            running = any(z == zone_id for z, _ in self._event_ids)
            for ch in self._channels.values():
                if ch.device.zone_id == zone_id and ch.cfg.measurand not in values:
                    # Nothing is announced because of a reading we do not believe ourselves. It may end what was.
                    value = self.trusted(zone_id, ch.cfg.measurand).value if ch.track and not running else self._fresh_value(ch.cfg.channel_id)
                    if value is not None:
                        values[ch.cfg.measurand] = value
            for c in self._tracker.update(zone_id, values, self._profile, now):
                key = (c.zone_id, c.condition_id)
                if c.started:
                    log.info("condition started: %s in %s", c.condition_id, zone_id)
                    self._event_ids[key] = self.store.start_event(
                        condition_id=c.condition_id, zone_id=zone_id, label=c.label,
                        session_id=self.session_id, boot_id=self.boot_id, mono_ns=now, ts_utc=self.clock.utc())
                elif key in self._event_ids:
                    self.store.end_event(self._event_ids.pop(key), self.clock.utc())

    def _inject(self) -> None:
        """Development only. Real drivers have no inject() and are skipped twice over."""
        for row in self.store.injections_after(self._injection_id):
            self._injection_id = row["id"]
            ch = self._channels.get(row["channel_id"])
            if ch is None or ch.origin is not Origin.SIM or not registry.can_be_moved(ch.device.driver):
                log.warning("injection ignored: %s cannot be changed from here", row["channel_id"])
                continue
            try:
                self._drivers[ch.device.device_id].inject(
                    row["channel_id"], row["kind"], row["value"], row["duration_s"])
                log.info("injected %s on %s", row["kind"], row["channel_id"])
            except ValueError as e:
                log.warning("injection ignored: %s", e)
