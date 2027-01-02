"""What each KPI means. The numbers come only from a saved eval/ run."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class KpiSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    url: str


class KpiResult(BaseModel):
    """Where the numbers of a KPI stand in results/<file>.json (eval/registry.py reads them)."""

    model_config = ConfigDict(extra="forbid")

    file: str
    values: dict[str, str] = Field(min_length=1)      # short name -> path in the file
    shown: str                        # a sentence with those names in it
    met: list[str] = []               # all must hold, such as "a >= 0.9". Empty: no goal was set


class KpiArea(BaseModel):
    """One part of the smart building phase, tested together."""

    model_config = ConfigDict(extra="forbid")

    name: str
    basis: str                        # what it was measured on
    command: str | None = None
    try_it: str | None = None


class KpiWish(BaseModel):
    """Something the brief of that phase asks to measure."""

    model_config = ConfigDict(extra="forbid")

    text: str
    gap: str                          # what our numbers do not cover


class KpiDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    group: Literal["required", "proposal", "review", "added", "system", "smart"]
    question: str
    try_it: str | None = None         # how anyone can see it in the app. The group smart says it once for each area
    how: str
    target: str
    needs: list[Literal["model", "kit", "people", "pi"]] = []
    source: KpiSource | None = None
    asks: list[str] = []
    area: str | None = None
    before: str | None = None         # what the app or the simplest method could do
    result: KpiResult | None = None
    why_not: str | None = None        # there is no number, and why
    note: str | None = None

    @model_validator(mode="after")
    def _complete(self):
        if self.group != "smart":
            if not self.try_it:
                raise ValueError("say how to see it in the app (try_it)")
        elif not (self.area and self.before and self.asks) or (self.result is None) == (self.why_not is None):
            raise ValueError("needs an area, what was possible before, what it answers, and either a result or why there is none")
        return self


class KpiRegistry(BaseModel):
    """Everything in config/kpis.yaml."""

    kpis: dict[str, KpiDefinition]
    areas: dict[str, KpiArea]
    asked: dict[str, KpiWish]

    @model_validator(mode="after")
    def _known(self):
        for name, k in self.kpis.items():
            if (k.area and k.area not in self.areas) or not set(k.asks) <= set(self.asked):
                raise ValueError(f"{name}: unknown area or wish")
        return self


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
