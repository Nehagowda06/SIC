"""What a sensor produced, and how far we trust it."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Origin(StrEnum):
    LIVE = "live"
    SIM = "sim"
    REPLAY = "replay"


class Flag(StrEnum):
    READ_FAILED = "READ_FAILED"
    OUT_OF_RANGE = "OUT_OF_RANGE"
    SPIKE = "SPIKE"
    STUCK = "STUCK"
    DRIFT_CANDIDATE = "DRIFT_CANDIDATE"
    WARMING_UP = "WARMING_UP"
    UNCALIBRATED = "UNCALIBRATED"
    CLOCK_UNSYNCED = "CLOCK_UNSYNCED"


class Quality(StrEnum):
    VALID = "valid"
    DEGRADED = "degraded"
    INVALID = "invalid"


INVALIDATING = frozenset(
    {Flag.READ_FAILED, Flag.OUT_OF_RANGE, Flag.SPIKE, Flag.WARMING_UP}
)


def quality_of(flags) -> Quality:
    flags = set(flags)
    if flags & INVALIDATING:
        return Quality.INVALID
    return Quality.DEGRADED if flags else Quality.VALID


class RawReading(BaseModel):
    """What a driver returns. Drivers never add timestamps, flags or corrections."""

    model_config = ConfigDict(extra="forbid")

    channel_id: str
    value: float | None
    raw: float | int | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _error_required_when_failed(self):
        if self.value is None and not self.error:
            raise ValueError("a reading with value=None must say why in 'error'")
        return self


class FlagDetail(BaseModel):
    flag: Flag
    detail: str = ""


class RemoteReading(RawReading):
    """A reading on its way from a Raspberry Pi to a dashboard somewhere else."""

    age_s: float = Field(ge=0)


class Observation(BaseModel):
    """One stored row of `observations`, with its flags."""

    id: int
    channel_id: str
    zone_id: str
    value: float | None
    raw: float | None = None
    unit: str
    error: str | None = None
    ts_utc: str
    mono_ns: int
    boot_id: str
    clock_synced: bool
    origin: Origin
    session_id: str
    flags: list[Flag] = []

    @property
    def quality(self) -> Quality:
        return quality_of(self.flags)
