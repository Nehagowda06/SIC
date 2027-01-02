"""Investigations and work orders: why something is probably wrong, who agreed to act, and what turned out to be true."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


Specialist = Literal["sensor", "equipment", "air", "power", "wear", "camera", "sound", "building", "memory"]
Verdict = Literal["likely", "possible", "open"]        # open: the evidence does not favour one cause
WorkState = Literal["proposed", "approved", "declined", "gone", "done"]
WorkResult = Literal["fixed", "still_there"]


class CauseConfig(_Strict):
    label: str
    signs: dict[str, int]            # finding -> how much it speaks for this cause (negative: against it)
    do: str                          # the first thing to do when this is the cause
    manual: str | None = None        # what to ask the documents about this equipment


class InvestigationPlan(_Strict):
    """One kind of fault: which specialists look into it, and what could be behind it. In config/causes.yaml."""

    ask: list[Specialist] = Field(min_length=1)
    causes: dict[str, CauseConfig] = Field(min_length=2)


class CausesConfig(_Strict):
    due_h: dict[Literal[1, 2, 3, 4], float]
    findings: dict[str, str]         # every finding a specialist can report, in words. {} is filled in with what was seen
    faults: dict[str, InvestigationPlan]


class Finding(BaseModel):
    by: Specialist
    sign: str
    text: str
    readings: tuple[int, int] | None = None       # first and last stored reading it rests on
    channel_id: str | None = None


class RankedCause(BaseModel):
    cause: str
    label: str
    points: int
    do: str


class ManualNote(BaseModel):
    """A passage of a manual that fits a possible cause. It never changes the order of the causes."""

    manual_id: int
    title: str
    page: int
    text: str
    cause: str                       # the label of the cause it was looked up for


class Investigation(BaseModel):
    verdict: Verdict
    findings: list[Finding]
    causes: list[RankedCause]        # best supported first
    asked: list[Specialist]
    manuals: list[ManualNote] = []


# ------------------------------------------------------------- putting an investigation into words

class WordingRules(_Strict):
    """What a model may do with the findings of an investigation. In config/wording.yaml."""

    filler: frozenset[str]
    small: frozenset[str]
    may_drop: frozenset[str]
    same: list[list[str]]
    likely: list[str]
    possible: list[str]
    link: list[str]
    against: list[str]
    always: list[str]
    instead: dict[str, str]
    max_sentences: int = Field(ge=1)
    max_sources: int = Field(ge=1, le=3)

    @field_validator("filler", "small", "may_drop", mode="before")
    @classmethod
    def _split(cls, v):
        return frozenset(v.split()) if isinstance(v, str) else v


class Sentence(_Strict):
    """What a model writes. `uses` names its sources: C1 is the best supported cause, F1, F2 ... are the findings."""

    kind: Literal["cause", "found", "against"]
    uses: list[str]
    text: str


class Sentences(_Strict):
    sentences: list[Sentence]


class CheckedSentence(BaseModel):
    text: str
    uses: list[str]
    by: Literal["model", "app"]


class WordingDecision(BaseModel):
    """What the checks said about one sentence of a model. No rule: it was accepted."""

    text: str
    uses: list[str] = []                          # the sources it really rests on, after the check
    rule: str | None = None
    detail: str | None = None


class Wording(BaseModel):
    sentences: list[CheckedSentence]
    by_model: bool                   # False: the built-in wording, because there is no model or too little of its text was left
    decisions: list[WordingDecision] = []
    schema_ok: bool = True
