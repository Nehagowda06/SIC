"""One question through one model: ask, repair once if the format is wrong, then gate."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from copilot.contracts import EvidencePack, GateResult, Inventory
from copilot.gate import gate
from copilot.policy import Policy

from .base import LLMProvider
from .prompt import build_request, repair_request

log = logging.getLogger("copilot.llm")


@dataclass
class Outcome:
    result: GateResult
    raw_text: str
    model: str
    attempts: int
    first_pass_ok: bool          # reported on its own, separate from the rate after the repair
    latency_ms: float
    note: str | None = None      # why nothing from the model can be shown
    provider: str = ""
    failed: list[str] = field(default_factory=list)     # models asked before this one, and what went wrong


def run(provider: LLMProvider, pack: EvidencePack, inventory: Inventory, policy: Policy,
        images: list[bytes] = ()) -> Outcome:
    started = time.perf_counter()
    request = build_request(pack, policy, images, trained=provider.trained)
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
    return Outcome(result, raw.text, raw.model, attempts, first_pass_ok, (time.perf_counter() - started) * 1000, note,
                   provider.name)


def run_chain(providers: list[LLMProvider], pack: EvidencePack, inventory: Inventory, policy: Policy,
              images: list[bytes] = ()) -> Outcome:
    """The first model whose answer survives the gate. If none does, the last outcome, with its note."""
    failed: list[str] = []
    last: Outcome | None = None
    for provider in providers:
        started = time.perf_counter()
        try:
            last = run(provider, pack, inventory, policy, images)
        except Exception as e:
            log.warning("%s gave no answer: %s: %s", provider.name, type(e).__name__, e)
            last = Outcome(GateResult(schema_ok=False, decisions=[]), "", provider.name, 1, False,
                           (time.perf_counter() - started) * 1000, "The model gave no answer.", provider.name)
        last.failed = list(failed)
        if last.note is None:
            return last
        failed.append(f"{provider.name}: {last.note}")
    return last
