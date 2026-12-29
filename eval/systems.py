"""The systems being compared, and one plain form for what each of them said.

  A   the model on raw telemetry            C1  the model on our evidence pack, unchecked
  B   the model on retrieved records        C2  the same generations as C1, after the gate
  T   no model: the built-in template answers after the gate
"""

from __future__ import annotations

import time

from pydantic import ValidationError

from copilot.contracts import Claim, CopilotResponse, GateResult
from copilot.evidence.telemetry import raw_telemetry, retrieved_records
from copilot.gate import gate
from copilot.llm import LLMProvider, LLMRequest, TemplateProvider, pipeline
from copilot.llm.http import ProviderError
from copilot.llm.baseline import direct_request, retrieval_request
from copilot.llm.prompt import repair_request

from .said import Answer, Cited, Said
from .world import World

WINDOW_S = 1800


def _said(world: World, c: Claim, text: str, known: dict[str, Cited]) -> Said:
    cited = [known[h] for h in c.evidence if h in known]
    zone = next((z for z, cfg in world.inv.zones.items() if cfg.label.lower() in text.lower()), None)
    zone = zone or next((x.zone for x in cited if x.zone), None)
    return Said(c.type, text, c.quantity, zone, c.value, c.unit, c.window_s, c.direction, c.action_id,
                handles=len(c.evidence), cited=cited)


def _baseline(world: World, name: str, provider: LLMProvider, request: LLMRequest, known: dict[str, Cited]) -> Answer:
    """One repair after a badly formed reply, exactly as our own pipeline does."""
    started, claims, tries = time.perf_counter(), None, 0
    while claims is None and tries < 2:
        try:
            text = provider.generate(request).text
        except ProviderError:             # the same as for ours: no answer in time is a failed one
            break
        tries += 1
        try:
            claims = CopilotResponse.model_validate_json(text).claims
        except ValidationError as e:
            request = repair_request(request, text, str(e)[:300])
    said = [_said(world, c, c.text, known) for c in claims or []]
    return Answer(name, said, tries == 1 and claims is not None, claims is not None, (time.perf_counter() - started) * 1000)


def _gated(world: World, name: str, result: GateResult, known: dict[str, Cited], **kw) -> Answer:
    """What a person would see: the wording after the gate, with the claim's own numbers."""
    said = []
    for d in result.decisions:
        if d.rendered and d.claim:
            said.append(_said(world, d.claim, d.rendered.text, known))
            said[-1].warned = bool(d.rendered.caveats) or d.rendered.certainty == "unsure"
    return Answer(name, said, **kw)


def direct(world: World, question: str, provider: LLMProvider) -> Answer:
    data = raw_telemetry(world.store, world.inv, world.policy, "eval", world.clock.mono_ns(), WINDOW_S)
    return _baseline(world, "A", provider, direct_request(question, data, world.policy, world.policy.default_profile), {})


def retrieval(world: World, question: str, provider: LLMProvider) -> Answer:
    records = retrieved_records(world.store, world.inv, world.policy, "eval", world.clock.mono_ns(), WINDOW_S, question)
    known = {r["id"]: Cited(r["quantity"], r["zone_id"], r["value"]) for r in records}
    return _baseline(world, "B", provider,
                     retrieval_request(question, records, world.policy, world.policy.default_profile), known)


def ours(world: World, question: str, provider: LLMProvider | None) -> list[Answer]:
    """C1 and C2 from one generation, or T when there is no model."""
    pack = world.pack(question)
    known = {i.handle: Cited(i.quantity, i.zone_id, i.shown, i.direction) for i in pack.items}
    template = gate(TemplateProvider(world.policy).generate(LLMRequest(pack=pack)).text, pack, world.inv, world.policy)
    if provider is None:
        return [_gated(world, "T", template, known)]
    started = time.perf_counter()
    try:
        out = pipeline.run(provider, pack, world.inv, world.policy)
    except ProviderError:             # no answer counts as a failed one, and a person would see the built-in answer
        lost = dict(first_pass_ok=False, schema_ok=False, latency_ms=(time.perf_counter() - started) * 1000)
        return [Answer("C1", [], **lost), _gated(world, "C2", template, known, **lost)]
    facts = dict(first_pass_ok=out.first_pass_ok, schema_ok=out.result.schema_ok, latency_ms=out.latency_ms)
    raw = [_said(world, d.claim, d.claim.text, known) for d in out.result.decisions if d.claim and not d.added_by_gate]
    return [Answer("C1", raw, **facts), _gated(world, "C2", template if out.note else out.result, known, **facts)]
