"""Turns an evidence pack into a model request.

The prompt helps a model do well. It is not a defence: the gate is.
"""

from __future__ import annotations

import json
from importlib.resources import files
from typing import get_args

from copilot.contracts import ClaimType, EvidencePack, Quality
from copilot.policy import Policy

from .base import LLMRequest


def build_request(pack: EvidencePack, policy: Policy, images: list[bytes] = (), trained: bool = False) -> LLMRequest:
    """`trained` is our own model. It learned the rules in training, so its prompt is short, which matters on a Pi.

    training/build.py makes its examples with this same function, so what the model
    sees in use is exactly what it was trained on.
    """
    system = files("copilot.llm").joinpath(f"prompts/{'own' if trained else 'system'}.md").read_text(encoding="utf-8")
    body = {
        "question": pack.question,
        **({"earlier_question": pack.earlier_question} if pack.earlier_question else {}),
        **({"part_of_day": pack.part_of_day} if pack.part_of_day else {}),
        "evidence": [_item(i) for i in pack.items if i.quality != Quality.INVALID and not i.stale],
        "must_say_unknown": pack.must_abstain_on,
        "allowed_actions": {a: policy.actions.actions[a].text for a in pack.allowed_actions},
        "max_recommendations": policy.rules.max_recommendations,
    }
    if images:
        body["photo_categories"] = policy.lexicon.visual_categories
    return LLMRequest(pack=pack, system=system, prompt=json.dumps(body, ensure_ascii=False, separators=(",", ":")),
                      images=list(images), schema=response_schema([i.handle for i in pack.items], pack.allowed_actions))


def _item(i) -> dict:
    keep = {
        "handle": i.handle, "kind": i.kind, "about": i.label, "room": i.zone_label, "quantity": i.quantity,
        "metric": i.metric, "value": i.shown, "unit": i.unit, "state": i.state_label, "window_s": i.window_s,
        "direction": i.direction, "reason": i.reason, "text": i.text,
        "caution": " ".join(i.caveats) or None,
    }
    return {k: v for k, v in keep.items() if v is not None}


def response_schema(handles: list[str] | None, actions: list[str] | None) -> dict:
    """The response contract in the plain JSON Schema subset that every provider accepts.

    Handles and actions are listed out where known, so constrained decoding cannot
    invent one. The baselines in eval/ pass None and get the same shape without the lists.
    """
    def maybe(type_: str, **kw) -> dict:
        return {"type": [type_, "null"], **kw}

    handle = {"type": "string", **({"enum": handles} if handles else {})}
    claim = {
        "type": {"type": "string", "enum": list(get_args(ClaimType))},
        "evidence": {"type": "array", "items": handle, "maxItems": 8},
        "quantity": maybe("string"),
        "value": maybe("number"),
        "unit": maybe("string"),
        "window_s": maybe("integer"),
        "direction": maybe("string", enum=["rising", "falling", "no_clear_trend", None]),
        "action_id": maybe("string", **({"enum": [*actions, None]} if actions else {})),
        "text": {"type": "string"},
    }
    return {
        "type": "object",
        "properties": {"claims": {"type": "array", "maxItems": 16, "items": {
            "type": "object", "properties": claim, "required": ["type", "evidence", "text"],
            "additionalProperties": False}}},
        "required": ["claims"],
        "additionalProperties": False,
    }


def repair_request(request: LLMRequest, bad_output: str, error: str) -> LLMRequest:
    """One more try after output that did not fit the schema."""
    return LLMRequest(
        pack=request.pack, system=request.system, images=request.images, schema=request.schema,
        prompt=f"{request.prompt}\n\nYour last reply was not valid: {error}\nIt began: {bad_output[:300]!r}\n"
               "Reply again with only the JSON object.")
