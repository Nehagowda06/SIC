"""What each KPI means. The numbers come only from a saved eval/ run."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class KpiSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    url: str


class KpiDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    group: Literal["required", "proposal", "review", "added", "system"]
    question: str
    try_it: str                       # how anyone can see it in the app
    how: str
    target: str
    needs: list[Literal["model", "kit", "people", "pi"]]
    source: KpiSource | None = None


class KpiValue(BaseModel):
    """`shown` is ready to read. `detail` holds the numbers behind it."""

    shown: str | None                 # None means not measured
    why_not: str | None = None
    met: bool | None = None           # against its target. None: there is no goal to meet, or nothing was measured
    detail: dict = {}


class EvalRun(BaseModel):
    run_id: str
    created_utc: str
    origin: Literal["live", "sim"]    # where the base recordings came from
    provider: str
    model: str
    sessions: int
    reportable: bool                  # False: simulated sensors, or no real model
    caveats: list[str]
    kpis: dict[str, KpiValue]
