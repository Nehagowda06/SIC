"""The sensor inventory: what this installation has and what it may claim."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .air_unit import TEMPERATURES, AirUnitConfig
from .camera import CameraConfig
from .sound import MicrophoneConfig


class _Strict(BaseModel):
    # A typo in YAML must fail loudly, not be ignored.
    model_config = ConfigDict(extra="forbid")


def _module_name(v: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", v):
        raise ValueError("driver must be a lower-case module name")
    return v


class AlarmConfig(_Strict):
    """Hazard thresholds. `below` suits MQ sensors, whose Rs/R0 falls with gas."""

    direction: Literal["above", "below"]
    trigger: float
    clear: float
    confirm_s: float | None = Field(default=None, gt=0)   # after a reading past the trigger, read again this soon

    @model_validator(mode="after")
    def _clear_is_on_the_quiet_side(self):
        ok = self.clear > self.trigger if self.direction == "below" else self.clear < self.trigger
        if not ok:
            raise ValueError("alarm.clear must be on the quiet side of alarm.trigger")
        return self

    def past_trigger(self, value: float) -> bool:
        return value <= self.trigger if self.direction == "below" else value >= self.trigger

    def past_clear(self, value: float) -> bool:
        """True when the value is quiet enough to count towards clearing."""
        return value >= self.clear if self.direction == "below" else value <= self.clear


class SpikeConfig(_Strict):
    window: int = Field(default=11, ge=5)
    k: float = Field(default=4.0, gt=0)
    min_delta: float | None = None  # default: 3 x resolution, or the accuracy if larger


class DriftConfig(_Strict):
    baseline_s: float = Field(gt=0)
    recent_s: float = Field(gt=0)
    threshold: float = Field(gt=0)


class ChannelConfig(_Strict):
    channel_id: str
    measurand: str
    unit: str
    range: tuple[float, float]
    accuracy: float | None = None
    resolution: float = Field(gt=0)
    label: str | None = None
    may_claim: list[str] = Field(min_length=1)
    calibration: Literal["none", "factory", "field"] = "none"

    hazard: bool = False
    selective: bool = False
    alarm: AlarmConfig | None = None
    burn_in_s: float = 0
    warmup_s: float = 0

    stale_after_s: float | None = None  # default: 3 x interval, at least 5 s
    stuck_after_s: float | None = None
    spike: SpikeConfig | None = SpikeConfig()
    drift: DriftConfig | None = None
    trend_min_change: float | None = None  # default: 3 x resolution
    state_labels: dict[int, str] | None = None  # for on/off channels

    # Filled in by the collector from the calibrations table, never from YAML.
    calibration_values: dict[str, float] = Field(default_factory=dict, exclude=True)

    @model_validator(mode="after")
    def _consistent(self):
        if self.range[0] >= self.range[1]:
            raise ValueError(f"{self.channel_id}: range must be [low, high]")
        if self.hazard and self.alarm is None:
            raise ValueError(f"{self.channel_id}: a hazard channel needs an 'alarm' block")
        if self.alarm and not self.hazard:
            raise ValueError(f"{self.channel_id}: 'alarm' is only for hazard channels")
        return self

    @property
    def decimals(self) -> int:
        """Decimals worth showing, given the sensor's resolution."""
        return max(0, -math.floor(math.log10(self.resolution)))


class DeviceConfig(_Strict):
    device_id: str
    model: str
    driver: str
    zone_id: str
    interval_s: float = Field(gt=0)
    timeout_s: float = Field(default=2.0, gt=0)
    bus: dict[str, Any] = {}
    options: dict[str, Any] = {}
    place: tuple[float, float, float] | None = None   # metres from the room's corner, then height
    channels: list[ChannelConfig] = Field(min_length=1)

    @field_validator("driver")
    @classmethod
    def _driver_is_a_module_name(cls, v: str) -> str:
        return _module_name(v)

    @model_validator(mode="after")
    def _defaults_and_rules(self):
        for ch in self.channels:
            if ch.stale_after_s is None:
                ch.stale_after_s = max(5.0, 3 * self.interval_s)
            if ch.selective and self.model.upper().startswith("MQ"):
                raise ValueError(f"{ch.channel_id}: no MQ-series sensor is selective")
        return self


class Opening(_Strict):
    kind: Literal["window", "door"]
    wall: Literal["north", "east", "south", "west"]
    at: float = Field(default=0.5, ge=0, le=1)       # middle of the opening along the wall
    width: float = Field(default=1.2, gt=0)


class RoomPlan(_Strict):
    """Where a room is, in metres seen from above. Used only to draw the 3D home."""

    x: float
    y: float
    width: float = Field(gt=0)
    depth: float = Field(gt=0)
    kind: Literal["living", "bedroom", "kitchen", "office", "bathroom", "other"] = "other"
    openings: list[Opening] = []


class ZoneConfig(_Strict):
    label: str
    plan: RoomPlan | None = None                      # rooms without one are drawn side by side


class OutputConfig(_Strict):
    kind: Literal["console", "beep", "screen", "gpio_buzzer"]
    pin: int | None = None
    active_high: bool = True          # false for a buzzer board that sounds when its pin is low

    @model_validator(mode="after")
    def _pin(self):
        if self.kind == "gpio_buzzer" and self.pin is None:
            raise ValueError("gpio_buzzer needs a pin")
        return self


class ControlConfig(_Strict):
    """Something that can warm or cool a room.

    A person sets the target. The edge process does the switching. No model ever can.
    """

    control_id: str
    zone_id: str
    label: str = "air conditioner"                    # as it reads inside a sentence
    driver: str
    channel_id: str                                   # the temperature it works from
    can: list[Literal["cool", "heat"]] = Field(min_length=1)
    min_c: float = 18
    max_c: float = 30
    step_c: float = Field(default=0.5, gt=0)
    deadband_c: float = Field(default=0.5, gt=0)      # how far past the target before it starts
    helps_within_s: float = Field(default=900, gt=0)  # by then the room must have moved, or we say that it does not help
    min_switch_s: float = Field(default=180, ge=0)    # a compressor needs a rest between starts
    plan_ahead: bool = False                          # Auto plans the next day (edge/ahead.py). Refused for real equipment
    bus: dict[str, Any] = {}
    options: dict[str, Any] = {}

    @field_validator("driver")
    @classmethod
    def _driver_is_a_module_name(cls, v: str) -> str:
        return _module_name(v)

    @model_validator(mode="after")
    def _range(self):
        if self.min_c >= self.max_c:
            raise ValueError(f"{self.control_id}: min_c must be below max_c")
        return self


class SwitchConfig(_Strict):
    """Something in a room that is on or off. The same rules as for a control: a person decides, the edge process switches."""

    switch_id: str
    zone_id: str
    label: str                                        # as it reads inside a sentence: "exhaust fan"
    kind: Literal["fan", "exhaust_fan", "fresh_air_fan", "dehumidifier", "humidifier"]      # `requires` in actions.yaml
    driver: str
    bus: dict[str, Any] = {}
    options: dict[str, Any] = {}

    @field_validator("driver")
    @classmethod
    def _driver_is_a_module_name(cls, v: str) -> str:
        return _module_name(v)


class MeterConfig(_Strict):
    """An electricity meter that counts kWh upwards."""

    meter_id: str
    channel_id: str
    label: str = "electricity meter"
    shared: bool = False               # for the whole building. A home's own meter shows its numbers in that home only
    max_kw: float = Field(gt=0)        # more than this in an hour is a fault of the meter, not use


class Inventory(_Strict):
    site_id: str
    emergency_number: str = Field(min_length=1)  # required on purpose, no default
    zones: dict[str, ZoneConfig]
    outputs: list[OutputConfig] = Field(min_length=1)
    devices: list[DeviceConfig] = Field(min_length=1)
    controls: list[ControlConfig] = []
    switches: list[SwitchConfig] = []
    air_units: list[AirUnitConfig] = []          # central units that are only watched
    meters: list[MeterConfig] = []
    cameras: list[CameraConfig] = []             # shared places only. The edge process never opens one
    microphones: list[MicrophoneConfig] = []     # the same, beside a machine

    @model_validator(mode="after")
    def _unique_and_known(self):
        ids = [c.channel_id for c in self.channels]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate channel_id: {sorted(dupes)}")
        dev_ids = [d.device_id for d in self.devices]
        if len(set(dev_ids)) != len(dev_ids):
            raise ValueError("duplicate device_id")
        for d in self.devices:
            if d.zone_id not in self.zones:
                raise ValueError(f"{d.device_id}: unknown zone_id {d.zone_id!r}")
        zones = [c.zone_id for c in self.controls]
        if len(set(zones)) != len(zones):
            raise ValueError("a room can have only one control")
        for c in self.controls:
            source = next((x for d in self.devices if d.zone_id == c.zone_id for x in d.channels
                           if x.channel_id == c.channel_id), None)
            if source is None or source.measurand != "air_temperature":
                raise ValueError(f"{c.control_id}: channel_id must be a temperature channel in the same room")
        ids = [c.control_id for c in self.controls] + [w.switch_id for w in self.switches]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate control_id or switch_id")
        if len({(w.zone_id, w.kind) for w in self.switches}) != len(self.switches):
            raise ValueError("a room can have only one switch of each kind")
        for w in self.switches:
            if w.zone_id not in self.zones:
                raise ValueError(f"{w.switch_id}: unknown zone_id {w.zone_id!r}")
        self._air_units_fit()
        for c in self.cameras:
            if c.zone_id not in self.zones:
                raise ValueError(f"{c.camera_id}: unknown zone_id {c.zone_id!r}")
        if len({c.camera_id for c in self.cameras}) != len(self.cameras):
            raise ValueError("duplicate camera_id")
        for m in self.microphones:
            if m.zone_id not in self.zones:
                raise ValueError(f"{m.microphone_id}: unknown zone_id {m.zone_id!r}")
        if len({m.microphone_id for m in self.microphones}) != len(self.microphones):
            raise ValueError("duplicate microphone_id")
        for m in self.meters:
            c = next((c for c in self.channels if c.channel_id == m.channel_id), None)
            if c is None or c.measurand != "electricity_used" or c.unit != "kWh":
                raise ValueError(f"{m.meter_id}: channel_id must be a channel for electricity_used in kWh")
        counted = [c.channel_id for c in self.channels if c.measurand == "electricity_used"]
        if sorted(counted) != sorted(m.channel_id for m in self.meters):
            raise ValueError("every channel for electricity_used needs exactly one entry under meters")
        return self

    def _air_units_fit(self) -> None:
        for u in self.air_units:
            if u.zone_id not in self.zones:
                raise ValueError(f"{u.unit_id}: unknown zone_id {u.zone_id!r}")
            for point, channel_id in u.points.items():
                source = next((d for d in self.devices for c in d.channels if c.channel_id == channel_id), None)
                if source is None:
                    raise ValueError(f"{u.unit_id}: unknown channel {channel_id!r} for {point}")
                allowed = ("degC",) if point in TEMPERATURES else ("state",) if point in ("fan", "occupied") else ("pct",)
                if self.channel(channel_id).unit not in allowed:
                    raise ValueError(f"{u.unit_id}: {point} must be in {allowed[0]}")
                if u.speed != 1 and (source.driver != "replay" or float(source.options.get("speed", 1)) != u.speed):
                    raise ValueError(f"{u.unit_id}: speed must be that of the recording it plays")
        ids = [c.control_id for c in self.controls] + [w.switch_id for w in self.switches] + [u.unit_id for u in self.air_units]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate unit_id")

    def air_unit(self, unit_id: str) -> AirUnitConfig | None:
        return next((u for u in self.air_units if u.unit_id == unit_id), None)

    def is_private(self, channel_id: str) -> bool:
        """The meter of one home. Its numbers are for the people who live there."""
        return any(m.channel_id == channel_id and not m.shared for m in self.meters)

    def control_of(self, zone_id: str) -> ControlConfig | None:
        return next((c for c in self.controls if c.zone_id == zone_id), None)

    @property
    def equipment(self) -> list[str]:
        """What is connected here, by the names actions.yaml uses."""
        can = {x for c in self.controls for x in c.can}
        return [*(e for e, x in (("ac", "cool"), ("heater", "heat")) if x in can),
                *dict.fromkeys(w.kind for w in self.switches)]

    @property
    def channels(self) -> list[ChannelConfig]:
        return [c for d in self.devices for c in d.channels]

    def device_of(self, channel_id: str) -> DeviceConfig:
        for d in self.devices:
            if any(c.channel_id == channel_id for c in d.channels):
                return d
        raise KeyError(channel_id)

    def channel(self, channel_id: str) -> ChannelConfig:
        for c in self.channels:
            if c.channel_id == channel_id:
                return c
        raise KeyError(channel_id)

    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode("utf-8")).hexdigest()[:16]
