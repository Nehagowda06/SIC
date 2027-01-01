"""Microphones beside machines in shared rooms, and what counts as another sound than usual."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MicrophoneConfig(_Strict):
    """One microphone beside one machine. `shared` must be written down as true: there is none inside a home."""

    microphone_id: str
    zone_id: str
    label: str                           # the machine: "exhaust fan"
    shared: Literal[True]                # a plant room, a cellar, a roof. Never a home
    people_told: Literal[True]           # everybody who comes there knows that it is there and what it does
    source: str                          # mic:0 (its number on this computer), or a recording:config/...
    every_s: float = Field(default=600, ge=1, le=3600)   # from one recording to the next
    note: str | None = None              # for a recording: where it comes from

    @field_validator("microphone_id")
    @classmethod
    def _plain_name(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", v):
            raise ValueError("microphone_id: use lower-case letters, digits and hyphens")
        return v

    @field_validator("source")
    @classmethod
    def _known_kind(cls, v: str) -> str:
        if not re.match(r"mic:\d{1,3}$|recording:[^:]+$", v):
            raise ValueError("source must be mic:<number> or recording:<folder>")
        return v

    @property
    def recorded(self) -> bool:
        return self.source.startswith("recording:")

    @model_validator(mode="after")
    def _honest_and_rare(self):
        if self.recorded and not self.note:
            raise ValueError(f"{self.microphone_id}: say in `note` where the recording comes from")
        if not self.recorded and self.every_s < 60:
            raise ValueError(f"{self.microphone_id}: a real microphone listens once a minute at most")
        return self


class SoundRule(_Strict):
    """When a machine sounds different. The numbers were chosen on trial recordings (eval/sound.py)."""

    listen_s: float = Field(default=10, ge=2, le=30)     # one recording. Its sound is thrown away at once
    known: int = Field(default=200, ge=50)               # recordings of the running machine that say what is usual
    together: int = Field(default=24, ge=3)              # the newest ones, judged together
    shrink: float = Field(default=0.05, gt=0, lt=1)      # how far the learned spread is pulled towards an equal one
    over: float = Field(default=1.3, ge=1)               # so many times what the usual recordings reach themselves
    stands: float = Field(default=6, gt=0)               # dB between two groups of recordings: it runs and it stands still
    deaf_lasts: int = Field(default=3, ge=1)
    louder: float = Field(default=2, gt=0)               # dB, for the words only
    stopped: float = Field(default=10, gt=0)             # dB quieter: it may stand still
    tone: float = Field(default=6, gt=0)                 # dB that one narrow band stands out


Hearing = Literal["fine", "nothing", "too_loud", "gone"]      # gone: no recording arrives


class SoundChange(_Strict):
    """How the sound differs, for the words. Measured against the usual sound of the same machine."""

    times: float                         # distance as a share of the limit. Above 1: it sounds different
    louder_db: float                     # below 0: quieter
    where: Literal["low", "middle", "high"]      # the tones that changed most
    where_db: float
    tone_hz: int | None = None           # a narrow tone that was not there before


__all__ = ["Hearing", "MicrophoneConfig", "SoundChange", "SoundRule"]
