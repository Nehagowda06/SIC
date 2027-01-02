"""Shapes of the YAML files that hold vocabulary, rules, actions and preferences."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .inventory import Inventory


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
    name_includes: list[str] = []  # quantities whose names are part of this one's: "set temperature"
    forbidden_models: list[str] = []


class OccupantReport(_Strict):
    label: str
    terms: list[str]
    related: list[str] = []      # quantities worth showing
    unmeasured: list[str] = []   # quantities to be explicit about not knowing
    actions: list[str] = []
    together: list[list[list[str]]] = []             # or: one word from each group, anywhere in the sentence
    unless: list[str] = []                           # words with which it is something else: "sick of this heat"
    unless_first: list[str] = []                     # a sentence that begins like this only asks: "Is there a gas leak?"
    urgent: Literal["gas", "fire", "unwell", "fuel"] | None = None   # shows fixed steps instead of any answer (policy/hazard.py)
    outranks_range: bool = False # how the person feels now counts for more than the range they once saved


class Lexicon(_Strict):
    quantities: dict[str, QuantityTerm]
    occupant_reports: dict[str, OccupantReport] = {}
    trend_terms: list[str] = []
    follow_up_terms: list[str] = []              # "and", "what about": the question leans on the one before
    advice_terms: list[str] = []
    danger_terms: list[str] = []                 # no steps were due, but the answer still says when to leave and whom to call
    equipment_terms: list[str] = []              # "Is the AC working?" is about what was set, and if it helps
    manual_terms: list[str] = []                 # "How do I clean the filter?" is for a manual, not for a sensor
    people: list[str] = []                       # "Is my baby okay?" is no question about readings
    rooms: list[list[str]] = []                  # names of rooms a home may have. Each list is one kind of room.
    outside_terms: list[str] = []
    command_terms: list[str] = []                # an order to switch or set something
    asking_terms: list[str] = []                 # ...unless the person only asks whether to
    question_words: list[str] = []
    order_terms: dict[str, list[str]] = {}       # what an order asks for: off, cooler, warmer, or a control by name
    home_terms: list[str] = []                   # a question with none of these, that names nothing we know, is not about the home
    stat_terms: dict[str, list[str]] = {}       # mean, min, max
    visual_categories: dict[str, str] = {}      # what a photo claim may be about
    photo_words: list[str] = []                 # words that tie a possible cause to a photo
    rising_words: list[str]
    falling_words: list[str]
    steady_words: list[str]
    other_moment_words: list[str] = []           # not in a reading of this moment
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


class CertaintyRule(_Strict):
    """When our own network's numbers become "quite sure", "fairly sure" or "not sure"."""

    fairly_from: float = Field(default=0.15, gt=0, lt=1)     # chance that the sensor is wrong
    unsure_from: float = Field(default=0.4, gt=0, lt=1)
    try_until: float = Field(default=0.7, ge=0, le=1)     # Auto still acts on the best guess below this chance
    keep_until: float = Field(default=0.9, ge=0, le=1)    # ...and goes on below this one, while the room follows
    wide: float = Field(default=2.5, ge=1)                   # times the datasheet's own range


class WearRule(_Strict):
    """When equipment counts as weaker than it was (quality/wear.py)."""

    rest_min: float = Field(default=60, gt=0)           # so long it must have rested before a run that counts
    run_min: float = Field(default=30, gt=5)            # and so long it must run without a break
    around_min: float = Field(default=5, gt=0)          # readings of this many minutes make one temperature
    learn_starts: int = Field(default=40, ge=5)         # good starts that say what is usual
    learn_days: int = Field(default=10, ge=0)           # and they lie at least this far apart
    recent_starts: int = Field(default=6, ge=3)
    recent_days: int = Field(default=30, gt=0)
    weaker: float = Field(default=0.25, gt=0, lt=1)     # share of the usual strength that is gone
    least_c: float = Field(default=0.5, gt=0)           # a room that usually moves less cannot be judged
    most_spread: float = Field(default=0.3, gt=0)       # nor one where the good starts differ by more than this share


class Extreme(_Strict):
    """Heat and cold that an answer never passes over in silence."""

    hot_c: float = 35
    fan_up_to_c: float = 40
    cold_c: float = 12


class Rules(_Strict):
    extreme: Extreme = Extreme()
    trend: TrendRule = TrendRule()
    certainty: CertaintyRule = CertaintyRule()
    wear: WearRule = WearRule()
    auto_explain: AutoExplain = AutoExplain()
    max_recommendations: int = 3
    conditions: dict[str, Condition]


class Action(_Strict):
    text: str
    terms: list[str] = []       # words that name this action's equipment
    requires: str | None = None # equipment the profile must list
    must_know: str | None = None # not suggested while this is unknown in the room, unless a person says how they feel
    caveat: str | None = None


class Actions(_Strict):
    actions: dict[str, Action]


class Profile(_Strict):
    """Occupant preferences. Project defaults, not a comfort standard."""

    temp_min_c: float = Field(ge=5, le=40)
    temp_max_c: float = Field(ge=5, le=40)
    rh_min_pct: float = Field(ge=0, le=100)
    rh_max_pct: float = Field(ge=0, le=100)
    co2_max_ppm: float = Field(default=1500, ge=600, le=2000)     # only used where a real CO₂ sensor is
    equipment: list[str] = []

    @model_validator(mode="after")
    def _ordered(self):
        if self.temp_min_c >= self.temp_max_c or self.rh_min_pct >= self.rh_max_pct:
            raise ValueError("each minimum must be below its maximum")
        return self


class AheadRules(_Strict):
    """config/ahead.yaml"""

    steps_a_day: int = Field(ge=24, le=96)
    ahead_steps: int = Field(ge=8, le=192)
    learn_days: int = Field(ge=3)
    keep_days: int = Field(ge=7)
    least_steps_run: float = Field(gt=0)
    judged: int = Field(ge=8)
    start_every: int = Field(ge=1)
    slow_steps: list[int] = Field(min_length=1)
    lag_steps: list[int] = Field(min_length=1)
    fit_rounds: int = Field(ge=1)
    habit_rounds: int = Field(ge=1)
    search_again_days: int = Field(ge=1)
    daily_doubt: float = Field(ge=0)
    most_error_c: float = Field(gt=0)
    margin_c: float = Field(ge=0)
    correct_steps: int = Field(ge=1)
    correct_fades: float = Field(gt=0)
    hard: float = Field(gt=0)
    even: float = Field(ge=0)
    least_share: float = Field(ge=0, lt=1)
    takeover_c: float = Field(gt=0, le=2)
    bridge_steps: int = Field(ge=0, le=8)
    inside_c: float = Field(ge=0, le=1)


class Injection(_Strict):
    channel_id: str | None = None   # one exact channel, or
    measurand: str | None = None    # the first simulated channel of this kind, so it works in every home
    kind: str       # step, ramp, spike, stuck, dropout, hang, hold, release
    value: float | None = None
    duration_s: float = Field(gt=0, le=3600)

    @model_validator(mode="after")
    def _one_target(self):
        if (self.channel_id is None) == (self.measurand is None):
            raise ValueError("an injection needs either channel_id or measurand")
        return self

    def target(self, inventory: Inventory) -> str | None:
        """The channel this acts on in a given home, or None when the home has no such channel."""
        return next((c.channel_id for c in inventory.channels if self.channel_id in (None, c.channel_id)
                     and self.measurand in (None, c.measurand)), None)


class Scenario(_Strict):
    label: str
    injections: list[Injection] = Field(min_length=1)
