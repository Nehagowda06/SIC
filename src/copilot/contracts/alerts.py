"""Alerts raised by the edge process. No language model is involved in any of this."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

AlertKind = Literal["GAS_RESPONSE_ELEVATED", "GAS_MONITORING_UNAVAILABLE"]
# active: happening now. cleared: over, waiting for a person to acknowledge it.
# resolved: a monitoring fault that ended by itself.
AlertState = Literal["active", "cleared", "resolved"]


class Alert(BaseModel):
    id: int
    kind: AlertKind
    state: AlertState
    channel_id: str
    zone_id: str
    text: str
    reason: str = ""
    boot_id: str
    onset_mono_ns: int | None = None    # first reading past the threshold
    raised_mono_ns: int
    raised_utc: str
    cleared_utc: str | None = None
    observation_ids: list[int] = []
    acked_utc: str | None = None

    @property
    def needs_attention(self) -> bool:
        if self.kind == "GAS_MONITORING_UNAVAILABLE":
            return self.state == "active"
        return self.state == "active" or self.acked_utc is None
