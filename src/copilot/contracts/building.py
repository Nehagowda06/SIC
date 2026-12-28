"""The homes one dashboard looks after, and what a tenant may write to the manager about."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BoardConfig(_Strict):
    """A simulated board: `kit` has only the parts we own, `full` has every lab part we can use."""

    inventory: str
    link: str | None = None              # where anyone can open and start it


class HomeConfig(_Strict):
    label: str = Field(min_length=1)     # "Flat 101". Never a person's name.
    floor: str | None = None
    inventory: str                       # file name inside config/. Simulated, when `live` is given too
    live: str | None = None              # the real sensors of this home, used while the manager has it on Live
    live_from: Literal["here", "pi"] = "here"    # wired to this machine, or sent by a Raspberry Pi (copilot.relay)
    boards: dict[Literal["kit", "full"], BoardConfig] = {}       # virtual boards in web pages (lab/)


class MeetingPoint(_Strict):
    """Where the virtual boards and this app meet. Public on purpose: only made-up readings pass through it."""

    broker: str                          # an MQTT server
    port: int = 8883                     # with encryption. The boards themselves are too slow for that
    topic: str = Field(pattern=r"^[a-z0-9-]+$")


class BuildingConfig(_Strict):
    name: str
    meet: MeetingPoint | None = None     # needed for virtual boards
    homes: dict[str, HomeConfig] = Field(min_length=1)

    @field_validator("homes")
    @classmethod
    def _ids_are_file_names(cls, v: dict[str, HomeConfig]):
        for home_id in v:                # it names a database file and travels in a cookie
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", home_id):
                raise ValueError(f"home id {home_id!r}: use lower-case letters, digits and hyphens")
        labels = [h.label for h in v.values()]
        if len(set(labels)) != len(labels):
            raise ValueError("two homes have the same label")
        return v


Mode = Literal["demo", "kit", "full", "live"]


class Range(_Strict):
    min: float
    max: float
    step: float = Field(gt=0)


class DemoConfig(_Strict):
    """What anyone may change in a simulated home, from its own screen or from the dashboard."""

    air_temperature: Range
    relative_humidity: Range
    hold_s: float = Field(gt=0, le=7200)     # then the room goes back to its own values
    events: dict[str, str]                   # name -> scenario in scenarios.yaml


MessageState = Literal["new", "seen", "working", "done"]


class MessageKind(_Strict):
    label: str
    urgent: bool = False
    offered: bool = True                 # False: only the system files it, such as a report of a gas smell
