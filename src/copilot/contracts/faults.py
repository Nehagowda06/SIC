"""What can be wrong with the system, as config/faults.yaml describes it."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Advice(_Strict):
    causes: list[str] = Field(min_length=1)
    steps: list[str] = Field(min_length=1)           # in the order to try them


class FaultKind(Advice):
    level: Literal[1, 2, 3, 4]      # 1: people are less protected, 2: not working, 3: in doubt, 4: to do
    title: str
    means: str
    board: Advice | None = None     # instead, for a simulated board in a web page
