"""The homes one dashboard looks after, and what a tenant may write to the manager about."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HomeConfig(_Strict):
    label: str = Field(min_length=1)     # "Flat 101". Never a person's name.
    floor: str | None = None
    inventory: str                       # file name inside config/


class BuildingConfig(_Strict):
    name: str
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


MessageState = Literal["new", "seen", "working", "done"]


class MessageKind(_Strict):
    label: str
    urgent: bool = False
    offered: bool = True                 # False: only the system files it, such as a report of a gas smell
