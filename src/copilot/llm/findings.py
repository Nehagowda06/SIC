"""Asks a model to put the findings of an investigation into a few sentences, and lets only checked ones through.

Only a model on our own machine or network is asked: findings name rooms and habits of a home. What a device wrote itself is never
sent. The model has no part in the investigation: causes, points, first step and date are fixed before it is asked.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from importlib.resources import files

from copilot.contracts import Investigation, InvestigationPlan, Wording
from copilot.gate.findings import built_in, check, sources, weight
from copilot.policy import Policy

from .base import LLMProvider, LLMRequest
from .prompt import repair_request

log = logging.getLogger("copilot.llm")
SAY = {"likely": "Most likely", "possible": "Possibly"}


@dataclass
class Worded:
    wording: Wording
    provider: str | None = None
    model: str | None = None
    raw_text: str = ""
    attempts: int = 0
    first_pass_ok: bool = False
    latency_ms: float = 0


def writers(providers: list[LLMProvider]) -> list[LLMProvider]:
    """Who may be asked: nobody online, and not our own small model, which was never trained for this (2 of 13 on trial)."""
    return [p for p in providers if not p.hosted and not p.trained]


def build_request(found: Investigation, plan: InvestigationPlan, policy: Policy) -> LLMRequest:
    given = sources(found, policy.wording)
    weights = {f"F{n}": weight(f, found, plan) for n, f in enumerate(found.findings, 1)}
    body: dict = {"findings": {h: t for h, t in given.items() if h != "C1"}}
    handles = [h for h in given if h != "C1"]
    more = policy.wording.max_sources
    shapes = [_shape("found", [], handles, more)]
    speaks = sorted((h for h, x in weights.items() if x > 0), key=lambda h: -weights[h])
    if "C1" in given and speaks:
        against = [h for h, x in weights.items() if x < 0]
        cause = given["C1"] if given["C1"][1:2].isupper() else given["C1"][0].lower() + given["C1"][1:]
        body = {"begin": f"{SAY[found.verdict]} {cause}", "for": speaks, **({"against": against} if against else {}), **body}
        rest = [h for h in handles if h not in against]
        shapes = [_shape("cause", ["C1"], speaks, more - 1), _shape("found", [], rest, more), *([_shape("against", [], against, more)] if against else [])]
    sentence = {"anyOf": shapes}
    schema = {"type": "object", "properties": {"sentences": {"type": "array", "minItems": 1, "maxItems": policy.wording.max_sentences, "items": sentence}},
              "required": ["sentences"], "additionalProperties": False}
    return LLMRequest(pack=None, system=files("copilot.llm").joinpath("prompts/findings.md").read_text(encoding="utf-8"),
                      prompt=json.dumps(body, ensure_ascii=False, indent=1), schema=schema)


def _shape(kind: str, always: list[str], handles: list[str], n: int) -> dict:
    """One kind of sentence. Its sources come first, so the model has chosen them before it writes."""
    some = {"type": "string", "enum": handles}
    if always:
        tuples = [[*({"const": h} for h in always), *[some] * k] for k in range(1, n + 1)]
        uses = {"anyOf": [{"type": "array", "prefixItems": t, "minItems": len(t), "maxItems": len(t)} for t in tuples]}
    else:
        uses = {"type": "array", "items": some, "minItems": 1, "maxItems": n}
    return {"type": "object", "properties": {"kind": {"const": kind}, "uses": uses, "text": {"type": "string"}},
            "required": ["kind", "uses", "text"], "additionalProperties": False}


def word(providers: list[LLMProvider], found: Investigation, plan: InvestigationPlan, policy: Policy) -> Worded:
    """The first model on our own network whose main sentence survives. Otherwise the built-in wording."""
    last = Worded(built_in(found, plan, policy.wording))
    for provider in writers(providers):
        request, began = build_request(found, plan, policy), time.perf_counter()
        try:
            raw = provider.generate(request)
            wording = check(raw.text, found, plan, policy.wording)
            first, tries = wording.schema_ok, 1
            if not wording.by_model:                     # once more, with the reason
                why = next((f"{d.text!r} {d.detail}. Write the words of each finding, never its handle, and copy them fully" for d in wording.decisions if d.rule), "there is no sentence about the cause")
                raw, tries = provider.generate(repair_request(request, raw.text, why)), 2
                wording = check(raw.text, found, plan, policy.wording)
        except Exception as e:
            log.warning("%s did not word the findings: %s: %s", provider.name, type(e).__name__, e)
            continue
        last = Worded(wording, provider.name, raw.model, raw.text, tries, first, (time.perf_counter() - began) * 1000)
        if wording.by_model:
            return last
    return last


__all__ = ["Worded", "build_request", "word", "writers"]
