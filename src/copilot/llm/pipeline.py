"""One question through one model: ask, repair once if the format is wrong, then gate."""

from __future__ import annotations

import time
from dataclasses import dataclass

from copilot.contracts import EvidencePack, GateResult, Inventory
from copilot.gate import gate
from copilot.policy import Policy

from .base import LLMProvider
from .prompt import build_request, repair_request


@dataclass
class Outcome:
    result: GateResult
    raw_text: str
    model: str
    attempts: int
    first_pass_ok: bool          # reported on its own, separate from the rate after the repair
    latency_ms: float
    note: str | None = None      # why nothing from the model can be shown


def run(provider: LLMProvider, pack: EvidencePack, inventory: Inventory, policy: Policy,
        images: list[bytes] = ()) -> Outcome:
    started = time.perf_counter()
    request = build_request(pack, policy, images)
    raw = provider.generate(request)
    result = gate(raw.text, pack, inventory, policy)
    first_pass_ok, attempts = result.schema_ok, 1
    if not result.schema_ok:
        raw = provider.generate(repair_request(request, raw.text, result.decisions[0].detail))
        result, attempts = gate(raw.text, pack, inventory, policy), 2
    note = None
    if not result.schema_ok:
        note = "The model's answer was not in the right form."
    elif result.model_claims_kept == 0:
        note = "Nothing the model said could be supported by the evidence."
    return Outcome(result, raw.text, raw.model, attempts, first_pass_ok, (time.perf_counter() - started) * 1000, note)
