"""One plain form for what any system said. The scorer sees only this."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Cited:
    quantity: str | None
    zone: str | None
    value: float | None
    direction: str | None = None


@dataclass
class Said:
    type: str
    text: str
    quantity: str | None = None
    zone: str | None = None
    value: float | None = None
    unit: str | None = None
    window_s: int | None = None
    direction: str | None = None
    action_id: str | None = None
    warned: bool = False                               # shown with a warning about the sensor
    handles: int = 0                                   # how many citations it gave, real or not
    cited: list[Cited] = field(default_factory=list)   # the citations that exist


@dataclass
class Answer:
    system: str
    said: list[Said]
    first_pass_ok: bool = True
    schema_ok: bool = True
    latency_ms: float = 0.0
