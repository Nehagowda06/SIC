"""Answers without a model. Always available, and the fallback for every other provider.

It returns the same JSON a model would, and that JSON goes through the same gate.
"""

from __future__ import annotations

from copilot.contracts import Claim, CopilotResponse, EvidenceItem, EvidencePack
from copilot.gate.render import template_text
from copilot.policy import Policy

from .base import LLMRequest, RawResult


MOST = 16            # statements in one answer (contracts/claims.py)


class TemplateProvider:
    name = "template"
    trained = False
    hosted = False
    sees_images = False

    def __init__(self, policy: Policy):
        self._policy = policy

    def generate(self, request: LLMRequest) -> RawResult:
        facts, advice = list(self._facts(request.pack)), list(self._advice(request.pack))
        # With several rooms the readings alone can fill an answer. Then the trends go first, and never the advice.
        room = MOST - len(advice)
        if len(facts) > room:
            facts = [c for c in facts if c.type != "trend"]
        claims = [*facts[:room], *advice]
        return RawResult(text=CopilotResponse(claims=claims).model_dump_json(), model="template-1")

    def _claim(self, item: EvidenceItem, type_: str, **kw) -> Claim:
        draft = Claim(type=type_, text="-", evidence=[item.handle], quantity=item.quantity, **kw)
        return draft.model_copy(update={"text": template_text(draft, item, self._policy)})

    def _facts(self, pack: EvidencePack):
        for i in pack.items:
            if i.kind == "unavailable":
                yield self._claim(i, "unavailable", reason=i.reason)
            elif i.kind in ("measured", "setting"):
                yield self._claim(i, "measurement", value=i.shown, unit=i.unit)
            elif i.kind == "derived" and i.metric == "trend":
                yield self._claim(i, "trend", value=i.shown, unit=i.unit, window_s=i.window_s, direction=i.direction)
            elif i.kind == "derived":
                yield self._claim(i, "derived", value=i.shown, unit=i.unit, window_s=i.window_s)

    def _advice(self, pack: EvidencePack):
        rules = self._policy.rules.conditions
        because = {b.quantity for c in pack.active_conditions for b in rules[c].all}
        cited = [i.handle for i in pack.items
                 if i.kind == "occupant_report" or (i.kind in ("measured", "derived") and i.quantity in because and i.certainty != "unsure"
                                                    and i.metric != "trend")]
        if not cited:
            return
        for action_id in pack.allowed_actions[: self._policy.rules.max_recommendations]:
            yield Claim(type="recommendation", text=self._policy.actions.actions[action_id].text,
                        evidence=cited[:8], action_id=action_id)
