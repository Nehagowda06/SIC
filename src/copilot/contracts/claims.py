"""What a model may return, and what the gate decides about it."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .evidence import Certainty, Direction

ClaimType = Literal[
    "measurement", "derived", "trend", "unavailable",
    "visual", "hypothesis", "recommendation",
    "document",                  # only the gate adds this one. No model can write it
]


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ClaimType
    text: str = Field(min_length=1, max_length=400)
    evidence: list[str] = Field(max_length=8)
    quantity: str | None = None
    value: float | None = None
    unit: str | None = None
    window_s: int | None = None
    direction: Direction | None = None
    reason: str | None = None
    action_id: str | None = None


class CopilotResponse(BaseModel):
    """There is deliberately no summary field: prose outside a claim cannot be checked."""

    model_config = ConfigDict(extra="forbid")

    claims: list[Claim] = Field(max_length=16)


Status = Literal["accept", "accept_templated", "reject"]


class RenderedClaim(BaseModel):
    """The only text that may reach a user."""

    type: ClaimType
    text: str
    evidence: list[str]
    caveats: list[str] = []
    certainty: Certainty | None = None
    how_sure: str | None = None  # "Fairly sure. Most likely between 23.9 and 26.8 °C."
    note: str | None = None      # e.g. "Possible explanation, not verified"
    quantity: str | None = None
    minor: bool = False          # only a gap in the history, so it comes after the facts


class Decision(BaseModel):
    status: Status
    rule: str | None = None      # the gate rule behind a reject or a rewrite
    detail: str = ""
    claim: Claim | None = None
    added_by_gate: bool = False
    rendered: RenderedClaim | None = None


class GateResult(BaseModel):
    schema_ok: bool
    decisions: list[Decision]

    @property
    def rendered(self) -> list[RenderedClaim]:
        return [d.rendered for d in self.decisions if d.rendered is not None]

    @property
    def model_claims_kept(self) -> int:
        return sum(1 for d in self.decisions if d.rendered and not d.added_by_gate)
