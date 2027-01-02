"""Cameras that watch shared places of the building, and what counts as a change in their view."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CameraConfig(_Strict):
    """One camera. `shared` must be written down as true: there is no camera inside a home."""

    camera_id: str
    zone_id: str
    label: str = "camera"
    shared: Literal[True]                # a corridor, a cellar, a plant room. Never a home
    people_told: Literal[True]           # everybody who passes knows that it is there and what it does
    source: str                          # rtsp://10.0.0.5/..., http://10.0.0.5/snapshot.jpg, usb:0, or a recording:config/...
    seconds: float = Field(default=5, ge=1, le=60)       # between two pictures
    note: str | None = None              # for a recording: where it comes from

    @field_validator("camera_id")
    @classmethod
    def _names_a_folder(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", v):
            raise ValueError("camera_id: use lower-case letters, digits and hyphens")
        return v

    @field_validator("source")
    @classmethod
    def _known_kind(cls, v: str) -> str:
        if not re.match(r"(rtsp|http)://[^@]+$|usb:\d$|recording:[^:]+$", v):
            raise ValueError("source must be rtsp://, http://, usb:0 or recording:<file>, and never hold a password")
        return v

    @property
    def recorded(self) -> bool:
        return self.source.startswith("recording:")

    @model_validator(mode="after")
    def _a_recording_says_so(self):
        if self.recorded and not self.note:
            raise ValueError(f"{self.camera_id}: say in `note` where the recording comes from")
        return self


class ViewRule(_Strict):
    """When a view has changed. The numbers were chosen on trial pictures (eval/camera.py)."""

    frames: int = Field(default=12, ge=5)            # pictures behind one still picture. Whoever walks past is not in it
    apart: float = Field(default=0.40, gt=0, lt=2)   # how different a spot must look, beyond what the whole picture changed
    light: float = Field(default=1.0, ge=0)          # added to it for each 1.0 that the whole picture changed, as with other light
    strange: float = Field(default=0.25, gt=0, lt=2)     # a spot that is not as it was, light included
    everywhere: float = Field(default=0.5, gt=0, lt=1)   # more than this share of the picture is strange: the camera itself moved
    lasts: int = Field(default=3, ge=1)              # so many still pictures in a row must show it
    blind_lasts: int = Field(default=3, ge=1)
    moves: float = Field(default=20, gt=0)           # brightness that a block changes by when something moves in it
    moves_in: int = Field(default=4, ge=2)           # in so many frames of one still picture: somebody may stay there
    dark: float = Field(default=16, ge=0)            # mean brightness, 0 to 255
    flat: float = Field(default=6, ge=0)             # contrast of a covered lens
    blurred: float = Field(default=0.3, gt=0, lt=1)  # sharpness, as a share of what the known pictures have
    person: float = Field(default=0.3, gt=0, lt=1)   # how sure "somebody is there" must be. Low on purpose
    named: float = Field(default=0.5, gt=0, lt=1)    # how sure the picture model must be to name what changed
    known: int = Field(default=6, ge=1)              # pictures of the normal view that are kept
    keep_h: float = Field(default=72, gt=0)          # then the picture of a change is deleted


class ThingKind(_Strict):
    label: str                           # as it reads in a sentence: "a bag or suitcase"
    classes: list[int] = []              # what the picture model calls it (numbers of COCO). Empty: every other thing


class CameraRules(_Strict):
    view: ViewRule = ViewRule()
    things: dict[str, ThingKind] = Field(min_length=2)

    @model_validator(mode="after")
    def _has_a_way_out(self):
        if "other" not in self.things:
            raise ValueError("things needs 'other', for what the model does not know")
        return self


class Spot(_Strict):
    """Where the view changed, as shares of the picture."""

    x: float
    y: float
    width: float
    height: float
    apart: float


Sight = Literal["fine", "dark", "covered", "blurred", "other_view", "frozen", "silent"]
