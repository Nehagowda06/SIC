"""Shapes of the YAML files that hold vocabulary, rules, actions and preferences."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QuantityTerm(_Strict):
    label: str
    terms: list[str] = []        # names of the quantity; used for routing and for the gate
    exact_terms: list[str] = []  # case-sensitive names, such as "CO"
    hints: list[str] = []        # everyday words that point to it; routing only
    unavailable_reason: str | None = None
    note: str | None = None      # shown with every value, to help people read it
    named_gas: bool = False      # only a selective, calibrated channel may claim it
    never: bool = False          # no channel may ever claim it
    derived_from: list[str] = []
    forbidden_models: list[str] = []


class OccupantReport(_Strict):
    label: str
    terms: list[str]
    related: list[str] = []      # quantities worth showing
    unmeasured: list[str] = []   # quantities to be explicit about not knowing
    actions: list[str] = []
    urgent: bool = False         # shows the fixed gas steps and stops all other advice
    outranks_range: bool = False # how the person feels now counts for more than the range they once saved


class Lexicon(_Strict):
    quantities: dict[str, QuantityTerm]
    occupant_reports: dict[str, OccupantReport] = {}
    trend_terms: list[str] = []
    advice_terms: list[str] = []
    stat_terms: dict[str, list[str]] = {}       # mean, min, max
    visual_categories: dict[str, str] = {}      # what a photo claim may be about
    photo_words: list[str] = []                 # words that tie a possible cause to a photo
    rising_words: list[str]
    falling_words: list[str]
    steady_words: list[str]
    hedges: list[str]
    cause_words: list[str]
    banned_phrases: list[str]
    unit_words: dict[str, list[str]] = {}
    number_words: list[str] = []


class Bound(_Strict):
    quantity: str
    above: float | str | None = None   # a number, or "profile.<field>"
    below: float | str | None = None

    @model_validator(mode="after")
    def _one_side(self):
        if (self.above is None) == (self.below is None):
            raise ValueError("give exactly one of 'above' or 'below'")
        return self


class Condition(_Strict):
    label: str
    all: list[Bound] = Field(min_length=1)
    margin: float = 0       # how far back inside before it counts as over
    hold_s: float = 30      # how long it must last before an event is raised
    actions: list[str] = []
    avoid: list[str] = []   # actions that would make this worse


class TrendRule(_Strict):
    window_s: int = 1800
    min_span_s: int = 120


class AutoExplain(_Strict):
    min_gap_s: float = 300


class Rules(_Strict):
    trend: TrendRule = TrendRule()
    auto_explain: AutoExplain = AutoExplain()
    max_recommendations: int = 3
    conditions: dict[str, Condition]


class Action(_Strict):
    text: str
    terms: list[str] = []       # words that name this action's equipment
    requires: str | None = None # equipment the profile must list
    caveat: str | None = None


class Actions(_Strict):
    actions: dict[str, Action]


class Profile(_Strict):
    """Occupant preferences. Project defaults, not a comfort standard."""

    temp_min_c: float = Field(ge=5, le=40)
    temp_max_c: float = Field(ge=5, le=40)
    rh_min_pct: float = Field(ge=0, le=100)
    rh_max_pct: float = Field(ge=0, le=100)
    equipment: list[str] = []

    @model_validator(mode="after")
    def _ordered(self):
        if self.temp_min_c >= self.temp_max_c or self.rh_min_pct >= self.rh_max_pct:
            raise ValueError("each minimum must be below its maximum")
        return self


class Injection(_Strict):
    channel_id: str
    kind: str       # step, ramp, spike, stuck, dropout, hang
    value: float | None = None
    duration_s: float = Field(gt=0, le=3600)


class Scenario(_Strict):
    label: str
    injections: list[Injection] = Field(min_length=1)
