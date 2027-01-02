"""The evidence pack: everything an answer is allowed to rest on."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from .readings import Flag, Origin, Quality

EvidenceKind = Literal[
    "measured", "derived", "setting", "unavailable", "visual", "occupant_report", "profile",
    "document",                          # a passage of a manual, word for word
]
PartOfDay = Literal["morning", "afternoon", "evening", "night"]
Direction = Literal["rising", "falling", "no_clear_trend"]
Certainty = Literal["sure", "fairly", "unsure"]


class EvidenceItem(BaseModel):
    handle: str
    kind: EvidenceKind
    label: str                           # e.g. "Temperature, Living room"
    quantity: str | None = None
    metric: str | None = None            # latest, mean, min, max, trend, dew_point, heat_index
    channel_ids: list[str] = []
    zone_id: str | None = None
    zone_label: str | None = None

    value: float | None = None
    unit: str | None = None
    decimals: int = 1
    state_label: str | None = None       # for on/off channels; for a setting, what the equipment is doing
    accuracy: float | None = None

    certainty: Certainty | None = None   # from our own network (quality/doubt.py). None: not worked out
    low: float | None = None             # nine times in ten the true value is between these two
    high: float | None = None
    wrong: float | None = None           # chance that the sensor is off by more than its datasheet allows

    window_s: int | None = None
    direction: Direction | None = None   # only for trends, whose value is the change over the window
    n_used: int | None = None
    n_excluded: int | None = None

    age_s: float | None = None
    stale: bool = False
    quality: Quality = Quality.VALID
    flags: list[Flag] = []
    caveats: list[str] = []
    reason: str | None = None            # why it is unavailable
    text: str | None = None              # occupant report or profile wording, or the passage of a manual
    document_id: int | None = None       # for a passage: which manual, which page, and other pages about it
    page: int | None = None
    more_pages: list[int] = []

    origin: Origin | None = None
    obs_first: int | None = None         # first and last row behind this item
    obs_last: int | None = None

    @property
    def shown(self) -> float | None:
        """The value as displayed. Claims are compared with this, not with hidden digits."""
        return None if self.value is None else round(self.value, self.decimals)


class EvidencePack(BaseModel):
    question: str
    trigger: Literal["user", "event"] = "user"
    earlier_question: str | None = None  # what this one follows on from
    part_of_day: PartOfDay | None = None # None when the clock is not set
    about: list[str] = []                # quantities and rooms this question was about, for a follow-up
    about_zones: list[str] = []
    created_utc: str
    clock_ok: bool = True
    origin: Origin | None = None
    items: list[EvidenceItem]
    must_abstain_on: list[str] = []      # asked about, cannot be measured
    allowed_actions: list[str] = []
    action_reasons: dict[str, str] = {}  # action -> the condition that allows it
    active_conditions: list[str] = []
    gas_alert_active: bool = False
    gas_monitoring_unavailable: bool = False
    smell_reported: bool = False         # a person says they smell gas or smoke
    fire_reported: bool = False          # ...or see fire or thick smoke. Then the other is true as well
    unwell_reported: bool = False        # a person says someone feels ill
    fuel_reported: bool = False          # a person burns fuel indoors, or wants to
    gas_first: Literal["now", "not_over"] | None = None      # a tenant asks while a gas sensor reacts, or soon after
    notices: list[str] = []              # fixed sentences that belong to this answer, beside the claims. Never from a model

    @property
    def fixed_steps(self) -> bool:
        """The person needs fixed steps, not readings: normal ones could talk them out of acting. No model is asked."""
        return self.smell_reported or self.unwell_reported or self.fuel_reported or self.gas_first is not None

    def get(self, handle: str) -> EvidenceItem | None:
        return next((i for i in self.items if i.handle == handle), None)
