"""Canned outputs for tests and demonstrations. Never a source of real answers.

The file holds a JSON list. Each entry is returned in turn, as if a model wrote it:
a string is returned as is, anything else is returned as JSON.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

from .base import LLMRequest, RawResult


class ScriptedProvider:
    name = "scripted"
    trained = False
    hosted = False
    sees_images = True

    def __init__(self, outputs: list):
        if not outputs:
            raise ValueError("a scripted provider needs at least one output")
        self._outputs = itertools.cycle(outputs)

    @classmethod
    def from_file(cls, path: str | Path) -> ScriptedProvider:
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def generate(self, request: LLMRequest) -> RawResult:
        out = next(self._outputs)
        return RawResult(text=out if isinstance(out, str) else json.dumps(out), model="scripted")
