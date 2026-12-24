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
    group: Literal["required", "proposal", "review", "added"]
    question: str
    how: str
    target: str
    needs: list[Literal["model", "kit", "people", "pi"]]
    source: KpiSource | None = None


class KpiValue(BaseModel):
    """`shown` is ready to read. `detail` holds the numbers behind it."""

    shown: str | None                 # None means not measured
    why_not: str | None = None
    detail: dict = {}


class EvalRun(BaseModel):
    run_id: str
    created_utc: str
    origin: Literal["live", "sim"]    # where the base recordings came from
    provider: str
    model: str
    sessions: int
    reportable: bool                  # False means: a check of the tools, not a result
    caveats: list[str]
    kpis: dict[str, KpiValue]
