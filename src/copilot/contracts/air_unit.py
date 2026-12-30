"""A central air unit: which channels belong to it, how it is meant to run, and when a rule about it counts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


Point = Literal["supply", "supply_set", "outdoor", "mixed", "return", "fan", "cooling", "heating", "damper", "occupied"]
TEMPERATURES = ("supply", "supply_set", "outdoor", "mixed", "return")


class Normal(_Strict):
    """What was usual on days on which the unit was known to be fine, and how far it strayed from that."""

    usual_c: float
    within_c: float = Field(gt=0)


class Share(_Strict):
    """How much of the air came from outside on good days while the damper was about this far open."""

    opening: float
    usual: float
    within: float = Field(gt=0)


class AirUnitDesign(_Strict):
    """From the papers of the unit. Only the last three come from its readings, when somebody recorded good days. Temperatures in degrees Celsius, openings from 0 to 1."""

    damper_min: float = Field(ge=0, lt=1)              # outdoor air damper when outdoor air does not help
    free_cooling_below_c: float | None = None          # outdoor air helps below this...
    free_cooling_below_return_c: float | None = None   # ...or when it is this much colder than the return air
    free_cooling_above_c: float = -50                  # colder than this, the damper goes back to its minimum
    fan_heat_c: float = 1.1                            # how much the supply fan warms the air
    coils_off: Normal | None = None                    # supply minus mixed air while both valves are closed
    full_open: Normal | None = None                    # mixed minus outdoor air while the damper is fully open
    shares: list[Share] = []                           # share of outdoor air at other openings

    @model_validator(mode="after")
    def _one_limit(self):
        if self.free_cooling_below_c is not None and self.free_cooling_below_return_c is not None:
            raise ValueError("give only one of free_cooling_below_c and free_cooling_below_return_c")
        return self


class AirUnitConfig(_Strict):
    unit_id: str
    zone_id: str
    label: str                                         # as it reads inside a sentence: "central air unit"
    points: dict[Point, str]                           # what it is -> channel_id
    design: AirUnitDesign
    speed: float = Field(default=1, gt=0)              # a recording that plays faster than it was made

    @model_validator(mode="after")
    def _enough(self):
        if missing := {"supply", "mixed", "fan", "cooling"} - set(self.points):
            raise ValueError(f"{self.unit_id}: these points are needed: {sorted(missing)}")
        if len(set(self.points.values())) != len(self.points):
            raise ValueError(f"{self.unit_id}: one channel is used for two points")
        return self


class AirUnitRules(_Strict):
    """config/air_unit.yaml"""

    step_min: int = Field(gt=0)
    settle_min: int = Field(ge=0)
    change_min: int = Field(ge=0)
    hold_min: int = Field(gt=0)
    temperature_c: float = Field(gt=0)
    valve: float = Field(gt=0, lt=1)
    air_share: float = Field(gt=0, lt=1)
    apart_c: float = Field(gt=0)
    learned_margin_c: float = Field(gt=0)
    learned_margin_share: float = Field(gt=0, lt=1)
    works_from: float = Field(gt=0, lt=1)
    works_c: float = Field(gt=0)


__all__ = ["TEMPERATURES", "AirUnitConfig", "AirUnitDesign", "AirUnitRules", "Normal", "Point", "Share"]
