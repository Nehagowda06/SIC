"""Turns an evidence pack into a model request.

The prompt helps a model do well. It is not a defence: the gate is.
"""

from __future__ import annotations

import json
from importlib.resources import files

from copilot.contracts import EvidencePack, Quality
from copilot.policy import Policy

from .base import LLMRequest


def build_request(pack: EvidencePack, policy: Policy, images: list[bytes] = (), trained: bool = False) -> LLMRequest:
    """`trained` is our own model. It learned the rules in training, so its prompt is short, which matters on a Pi.

    training/build.py makes its examples with this same function, so what the model
    sees in use is exactly what it was trained on.
    """
    system = files("copilot.llm").joinpath(f"prompts/{'own' if trained else 'system'}.md").read_text(encoding="utf-8")
    if not trained:
        said = {g: " ".join(sorted(w)) for g, w in policy.plain_words.items()}
        system += "\n\nWords for every claim: " + " ".join(said[g] for g in ("grammar", "room", "climate", "reading"))
        system += f"\n\nAlso for a trend: {said['trends']}"
        system += f"\n\nAlso for a hypothesis: {said['trends']} {said['feelings']} {said['causes']}"
        system += f"\n\nAlso for a recommendation: everything above and {said['advice']}"
    body = {
        "question": pack.question,
        **({"earlier_question": pack.earlier_question} if pack.earlier_question else {}),
        **({"part_of_day": pack.part_of_day} if pack.part_of_day else {}),
        "evidence": [_item(i) for i in pack.items if i.kind != "document" and i.quality != Quality.INVALID and not i.stale],
        "must_say_unknown": pack.must_abstain_on,
        "allowed_actions": {a: policy.actions.actions[a].text for a in pack.allowed_actions},
        "max_recommendations": policy.rules.max_recommendations,
    }
    if images:
        body["photo_categories"] = policy.lexicon.visual_categories
    return LLMRequest(pack=pack, system=system, prompt=json.dumps(body, ensure_ascii=False, separators=(",", ":")),
                      images=list(images), schema=response_schema([i.handle for i in pack.items if i.kind != "document"], pack.allowed_actions))


def _item(i) -> dict:
    keep = {
        "handle": i.handle, "kind": i.kind, "about": i.label, "room": i.zone_label, "quantity": i.quantity,
        "metric": i.metric, "value": i.shown, "unit": i.unit, "state": i.state_label, "window_s": i.window_s,
        "direction": i.direction, "reason": i.reason, "text": i.text,
        "caution": " ".join(i.caveats) or None,
    }
    return {k: v for k, v in keep.items() if v is not None}


# What each kind of claim carries besides its type, evidence and text. The same fields the gate needs.
FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("measurement", ("quantity", "value", "unit")),
    ("derived", ("quantity", "value", "unit")),
    ("derived", ("quantity", "value", "unit", "window_s")),
    ("trend", ("quantity", "value", "unit", "window_s", "direction")),
    ("unavailable", ("quantity",)),
    ("visual", ("quantity",)),
    ("hypothesis", ("quantity",)),
    ("recommendation", ("action_id",)),
)


def response_schema(handles: list[str] | None, actions: list[str] | None) -> dict:
    """The response contract in the plain JSON Schema subset that every provider accepts.

    Handles and actions are listed out where known, so constrained decoding cannot
    invent one. The baselines in eval/ pass None and get the same shape without the lists.

    Every field is required, with one shape per kind of claim. llama-server writes required
    fields first and optional ones last, so an optional `value` would come after `text`, and
    a model that has written its sentence closes the claim and leaves the value out.
    """
    fields = {
        "quantity": {"type": "string"},
        "value": {"type": "number"},
        "unit": {"type": ["string", "null"]},
        "window_s": {"type": "integer"},
        "direction": {"type": "string", "enum": ["rising", "falling", "no_clear_trend"]},
        "action_id": {"type": "string", **({"enum": actions} if actions else {})},
    }
    handle = {"type": "string", **({"enum": handles} if handles else {})}

    def shape(kind: str, own: tuple[str, ...]) -> dict:
        properties = {"type": {"type": "string", "enum": [kind]},
                      "evidence": {"type": "array", "items": handle, "maxItems": 8},
                      **{f: fields[f] for f in own}, "text": {"type": "string"}}
        return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

    # With an empty list nothing may be recommended, so that shape is not offered at all.
    shapes = [shape(kind, own) for kind, own in FIELDS if kind != "recommendation" or actions != []]
    return {
        "type": "object",
        "properties": {"claims": {"type": "array", "maxItems": 16, "items": {"anyOf": shapes}}},
        "required": ["claims"],
        "additionalProperties": False,
    }


def repair_request(request: LLMRequest, bad_output: str, error: str) -> LLMRequest:
    """One more try after output that did not fit the schema."""
    return LLMRequest(
        pack=request.pack, system=request.system, images=request.images, schema=request.schema,
        prompt=f"{request.prompt}\n\nYour last reply was not valid: {error}\nIt began: {bad_output[:300]!r}\n"
               "Reply again with only the JSON object.")
