"""The comparison systems A and B of DESIGN.md section 10: the same model without our pack or gate.

Used by eval/ and by the dashboard's Compare. Nothing made from these reaches a resident.
"""

from __future__ import annotations

import json
from importlib.resources import files

from copilot.contracts import Profile
from copilot.policy import Policy

from .base import LLMRequest
from .prompt import response_schema


def _request(question: str, data: dict, handles: list[str] | None, policy: Policy, profile: Profile) -> LLMRequest:
    actions = {a: x.text for a, x in policy.actions.actions.items() if x.requires in (None, *profile.equipment)}
    system = files("copilot.llm").joinpath("prompts/baseline.md").read_text(encoding="utf-8")
    body = {
        "question": question, **data, "actions": actions,
        "person_prefers": {"temperature_degC": [profile.temp_min_c, profile.temp_max_c],
                           "humidity_pct": [profile.rh_min_pct, profile.rh_max_pct]},
        "max_recommendations": policy.rules.max_recommendations,
    }
    return LLMRequest(pack=None, system=system, prompt=json.dumps(body, ensure_ascii=False),
                      schema=response_schema(handles, list(actions)))


def direct_request(question: str, telemetry: list[dict], policy: Policy, profile: Profile) -> LLMRequest:
    return _request(question, {"telemetry": telemetry}, None, policy, profile)


def retrieval_request(question: str, records: list[dict], policy: Policy, profile: Profile) -> LLMRequest:
    shown = [{k: v for k, v in r.items() if k != "zone_id"} for r in records]
    return _request(question, {"records": shown}, [r["id"] for r in records], policy, profile)
