"""What every answer provider implements. The gate treats them all the same."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from copilot.contracts import EvidencePack


@dataclass
class LLMRequest:
    pack: EvidencePack | None        # only the template and scripted providers look at it
    system: str = ""
    prompt: str = ""
    images: list[bytes] = field(default_factory=list)    # JPEG
    schema: dict = field(default_factory=dict)


@dataclass
class RawResult:
    text: str                        # exactly what came back, unparsed
    model: str


class LLMProvider(Protocol):
    name: str
    hosted: bool                     # True when evidence leaves this device or its network
    sees_images: bool
    trained: bool                    # True for our own fine-tuned model, which needs only a short prompt

    def generate(self, request: LLMRequest) -> RawResult:
        """May raise. The caller then shows the template answer."""
        ...
