"""The claim gate. Pure and deterministic: same input, same verdict.

It never asks a model anything and never does I/O. Rule numbers match the table in
DESIGN.md section 7; keep the two together.
"""

from __future__ import annotations

import math
import re

from pydantic import ValidationError

from copilot.contracts import (
    Claim, CopilotResponse, Decision, EvidenceItem, EvidencePack, GateResult,
    Inventory, Quality,
)
from copilot.policy import Policy
from copilot.policy.text import (
    has_any, has_term, named_quantities, normalise, numbers_in, units_in,
)

from .render import render, template_text

# G3: which kinds of evidence can carry which kind of claim. Every cited item must fit.
FITS: dict[str, set[str]] = {
    "measurement": {"measured", "setting"},
    "derived": {"derived"},
    "trend": {"derived"},
    "unavailable": {"unavailable"},
    "visual": {"visual"},
    "hypothesis": {"measured", "derived", "occupant_report", "visual"},
    "recommendation": {"measured", "derived", "setting", "occupant_report", "profile"},
}
# G9: the plain-word groups of words.yaml each kind of claim may use.
FACT_WORDS = ("grammar", "room", "climate", "reading")
WORDS = {"trend": (*FACT_WORDS, "trends"),
         "hypothesis": (*FACT_WORDS, "trends", "feelings", "causes"),
         "recommendation": (*FACT_WORDS, "trends", "feelings", "causes", "advice")}
# ...and at least one item must be of these kinds, so advice cannot rest on preferences alone.
NEEDS_ONE: dict[str, set[str]] = {"recommendation": {"measured", "derived", "occupant_report"}}

Fail = tuple[str, str] | None    # (rule, detail)


def gate(response: str | dict | CopilotResponse, pack: EvidencePack, inventory: Inventory, policy: Policy) -> GateResult:
    parsed = _parse(response)
    if isinstance(parsed, str):
        result = GateResult(schema_ok=False, decisions=[Decision(status="reject", rule="G1", detail=parsed)])
    else:
        result = GateResult(schema_ok=True, decisions=[])
        advice = 0
        for claim in parsed.claims:
            if claim.type == "document":
                result.decisions.append(Decision(status="reject", rule="G14", detail="only the app quotes a manual", claim=claim))
                continue
            d = _judge(claim, pack, inventory, policy, advice)
            advice += d.rendered is not None and claim.type == "recommendation"
            result.decisions.append(d)
    _add_missing_abstentions(result, pack, policy)
    _add_passages(result, pack, policy)
    return result


def _parse(response) -> CopilotResponse | str:
    """G1: the output matches the schema."""
    try:
        if isinstance(response, CopilotResponse):
            return response
        if isinstance(response, str):
            return CopilotResponse.model_validate_json(response)
        return CopilotResponse.model_validate(response)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "output"
        return f"{where}: {first['msg']}"


def _judge(claim: Claim, pack: EvidencePack, inv: Inventory, policy: Policy, advice_so_far: int) -> Decision:
    def reject(fail) -> Decision:
        return Decision(status="reject", rule=fail[0], detail=fail[1], claim=claim)

    items = [pack.get(h) for h in claim.evidence]
    if not items or None in items:
        missing = [h for h, i in zip(claim.evidence, items) if i is None]
        return reject(("G2", f"no such evidence: {', '.join(missing)}" if missing else "no evidence cited"))

    fail = (
        _g3_kind(claim, items)
        or _g7_quality(items)
        or _g6_time(claim, items)
        or _g4_quantity(claim, items, inv, policy)
        or _g5_value(claim, items)
        or _g8_direction(claim, items)
        or _g10_action(claim, pack, policy, advice_so_far)
        or _g13_sure(claim, items)
    )
    if fail:
        return reject(fail)
    if claim.type == "measurement" and any(i.certainty == "unsure" for i in items):
        # A model may not state a reading as a fact when we are not sure of it ourselves.
        return Decision(status="accept_templated", rule="G13", detail="we are not sure about this reading", claim=claim,
                        rendered=render(claim, template_text(claim, items[0], policy), items, pack, policy))

    wording = _wording(claim, items, pack, inv, policy)
    if claim.type == "hypothesis":
        wording = wording or _off_topic(claim, items, policy) or _not_a_cause(claim, policy) or _unseen(claim, items, policy) or _blames(claim)
        # There is no template for a hypothesis, so bad wording means rejection.
        if wording:
            return reject(("G12", wording))
        return Decision(status="accept", claim=claim,
                        rendered=render(claim, normalise(claim.text), items, pack, policy))
    if claim.type in ("unavailable", "visual"):
        # Always our words. Abstentions are the point of the system, and a photo
        # claim cannot be checked for truth, so neither is left to free wording.
        wording = "this kind of claim always uses fixed wording"
    if wording:
        return Decision(status="accept_templated", rule="G9", detail=wording, claim=claim,
                        rendered=render(claim, template_text(claim, items[0], policy), items, pack, policy))
    return Decision(status="accept", claim=claim, rendered=render(claim, normalise(claim.text), items, pack, policy))


# --------------------------------------------------------------- structural rules

def _g3_kind(claim: Claim, items: list[EvidenceItem]) -> Fail:
    for i in items:
        if i.kind not in FITS[claim.type]:
            return "G3", f"{i.handle} is {i.kind} evidence, which cannot support a {claim.type} claim"
        if claim.type == "trend" and i.metric != "trend":
            return "G3", f"{i.handle} is not a trend"
        if claim.type == "derived" and i.metric == "trend":
            return "G3", f"{i.handle} is a trend, so the claim must be a trend claim"
    needed = NEEDS_ONE.get(claim.type)
    if needed and not any(i.kind in needed for i in items):
        return "G3", "needs a reading or a report behind it, not only preferences"
    return None


def _g4_quantity(claim: Claim, items: list[EvidenceItem], inv: Inventory, policy: Policy) -> Fail:
    if claim.type == "visual":
        if claim.quantity not in policy.lexicon.visual_categories:
            return "G4", f"{claim.quantity!r} is not something a photo may be used for"
        return None
    if claim.type not in ("measurement", "derived", "trend", "unavailable"):
        return None
    if claim.quantity is None:
        return "G4", "no quantity given"
    for i in items:
        if i.quantity != claim.quantity:
            return "G4", f"{i.handle} is about {i.quantity}, not {claim.quantity}"
    if claim.type == "unavailable":
        return None
    q = policy.lexicon.quantities.get(claim.quantity)
    if q is None or q.never:
        return "G4", f"{claim.quantity} may never be claimed"
    for i in items:
        if i.kind == "setting":
            if inv.control_of(i.zone_id) is None:
                return "G4", f"nothing in {i.zone_label} can be set"
            continue             # a person chose it, so no sensor needs to be allowed to claim it
        channels = [inv.channel(c) for c in i.channel_ids]
        may = {m for c in channels for m in c.may_claim}
        if q.derived_from:
            if not set(q.derived_from) <= may:
                return "G4", f"{claim.quantity} needs {' and '.join(q.derived_from)}"
        elif not channels or any(claim.quantity not in c.may_claim for c in channels):
            return "G4", f"{', '.join(i.channel_ids) or 'no channel'} may not claim {claim.quantity}"
        if q.named_gas and not all(c.selective and c.calibration != "none" for c in channels):
            return "G4", f"{claim.quantity} needs a selective, calibrated sensor"
    return None


def _same(stated: float, item: EvidenceItem, unsigned: bool = False) -> bool:
    shown = item.shown
    if shown is None or not math.isfinite(stated):
        return False
    half_step = 0.5 * 10 ** -item.decimals + 1e-9
    return abs(stated - shown) <= half_step or (unsigned and abs(abs(stated) - abs(shown)) <= half_step)


def _g5_value(claim: Claim, items: list[EvidenceItem]) -> Fail:
    if claim.type not in ("measurement", "derived", "trend"):
        return None
    if claim.value is None:
        if claim.type == "trend":
            return None      # "rising" on its own is a complete claim
        return "G5", "no value given"
    for i in items:
        if claim.unit != i.unit:
            return "G5", f"unit is {claim.unit}, but {i.handle} is in {i.unit}"
        if not _same(claim.value, i, unsigned=claim.type == "trend"):
            return "G5", f"value is {claim.value:g}, but {i.handle} says {i.shown:g}"
    return None


def _g6_time(claim: Claim, items: list[EvidenceItem]) -> Fail:
    for i in items:
        if i.stale:
            return "G6", f"{i.handle} is out of date"
        if claim.window_s is not None and claim.type in ("measurement", "derived", "trend") and claim.window_s != i.window_s:
            return "G6", f"window is {claim.window_s} s, but {i.handle} covers {i.window_s} s"
        if claim.type in ("derived", "trend") and i.window_s is not None and claim.window_s is None:
            return "G6", f"no window given; {i.handle} covers {i.window_s} s"
    return None


def _g7_quality(items: list[EvidenceItem]) -> Fail:
    """Degraded evidence is allowed, and render() attaches its caveats."""
    bad = [i.handle for i in items if i.quality == Quality.INVALID]
    return ("G7", f"{', '.join(bad)} failed its quality checks") if bad else None


def _g8_direction(claim: Claim, items: list[EvidenceItem]) -> Fail:
    if claim.type != "trend":
        return None
    for i in items:
        if claim.direction != i.direction:
            return "G8", f"direction is {claim.direction}, but {i.handle} says {i.direction}"
    return None


def _g10_action(claim: Claim, pack: EvidencePack, policy: Policy, advice_so_far: int) -> Fail:
    if claim.type != "recommendation":
        return None
    if pack.gas_alert_active or pack.fixed_steps:
        return "G10", "no advice is given while gas is suspected or someone feels ill"
    if claim.action_id not in pack.allowed_actions:
        return "G10", f"{claim.action_id!r} is not allowed right now"
    if advice_so_far >= policy.rules.max_recommendations:
        return "G10", "too many recommendations"
    return None


def _g13_sure(claim: Claim, items: list[EvidenceItem]) -> Fail:
    """Nothing is explained or advised because of a reading that may well be wrong."""
    doubted = [i.handle for i in items if i.certainty == "unsure"]
    if claim.type == "hypothesis" and doubted:
        return "G13", f"explains {', '.join(doubted)}, which may be wrong"
    if claim.type == "recommendation" and doubted and not any(
            i.kind in NEEDS_ONE["recommendation"] and i.certainty != "unsure" for i in items):
        return "G13", f"rests only on {', '.join(doubted)}, which may be wrong"
    return None


# ------------------------------------------------------------------ wording (G9, G12)

PEOPLE = {"people", "person", "persons", "someone", "somebody", "anyone", "children", "child", "family", "neighbours", "they", "you"}
BODIES_DO = {"add", "adds", "adding", "give", "gives", "giving", "breathe", "breathing", "warm", "warms", "warming", "in"}
FILLERS = {"and", "appliances", "at", "home", "may", "might", "could", "can", "be", "are", "is", "the", "here", "who", "more"}

def _wording(claim: Claim, items: list[EvidenceItem], pack: EvidencePack, inv: Inventory, policy: Policy) -> str | None:
    """Why the text cannot be shown as written, or None when it is fine."""
    lex, text = policy.lexicon, normalise(claim.text)
    if re.search(r"[.!?;]\s+\S", text):
        return "more than one sentence"
    for phrase in lex.banned_phrases:
        if has_term(text, phrase):
            return f"uses {phrase!r}"

    cited = {i.quantity for i in items if i.quantity} | ({claim.quantity} if claim.quantity else set())
    cited |= {s for q in cited if q in lex.quantities
              for s in (*lex.quantities[q].derived_from, *lex.quantities[q].name_includes)}
    for q in named_quantities(text, lex):
        if q not in cited:
            return f"mentions {policy.quantity_label(q)}, which its evidence does not cover"

    extra_units = units_in(text, lex) - {i.unit for i in items if i.unit}
    if extra_units and not _units_from_profile(extra_units, items, lex):
        return f"uses a unit its evidence does not have: {', '.join(sorted(extra_units))}"

    return (
        _strange_words(claim, text, items, policy)
        or _numbers(claim, text, items, inv, policy)
        or _direction_words(text, items, lex)
        or _zones(claim, text, items, pack, inv)
        or _equipment(claim, text, items, policy)
        or _setting(text, items)
    )


def _strange_words(claim: Claim, text: str, items: list[EvidenceItem], policy: Policy) -> str | None:
    """Only listed plain words, and words that belong to the evidence, may reach a screen."""
    lex, own = policy.lexicon, set()
    for i in items:
        own.add(i.zone_label or "")
        q = lex.quantities.get(i.quantity)
        for source in [q, *(lex.quantities[d] for d in (*q.derived_from, *q.name_includes))] if q else []:
            own |= {source.label, *source.terms}
        if i.unit:
            own |= set(lex.unit_words.get(i.unit, []))
        if i.kind == "profile":
            own |= {"°C", "%"}
        if i.kind == "occupant_report":
            own.add(i.text)
        if i.kind == "setting":
            own |= {"set", i.state_label or ""}
        if i.kind == "visual":
            own |= set(lex.photo_words)
    if claim.type == "recommendation":
        action = policy.actions.actions[claim.action_id]
        own |= {action.text, *action.terms}
    known = {w for phrase in own for w in _words(phrase)}.union(
        *(policy.plain_words[g] for g in WORDS.get(claim.type, FACT_WORDS)))
    if claim.type == "measurement":          # one reading, of now. "Last night it was 21" would make it another one
        known -= set(lex.other_moment_words)
    strange = [w for w in _words(text) if w not in known]
    if strange:
        return f"uses a word that is not on the plain word list: {strange[0]!r}"
    odd = re.search(r"[^\w\s.,;%°×'()/-]|\w[./]\w*[^\W\d_]", re.sub("µg/m³|µg/m3", "", text))
    return f"has an unexpected character near {odd.group(0)!r}" if odd else None


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", re.sub(r"'s\b", "", normalise(text).lower()))


def _units_from_profile(units: set[str], items: list[EvidenceItem], lex) -> bool:
    known = {u for i in items if i.kind == "profile" for u in units_in(i.text, lex)}
    return units <= known


def _numbers(claim: Claim, text: str, items: list[EvidenceItem], inv: Inventory, policy: Policy) -> str | None:
    lex = policy.lexicon
    labels = tuple(z.label for z in inv.zones.values())
    found = numbers_in(text, lex, ignore=labels)
    if claim.type in ("measurement", "derived") and not found and (items[0].kind == "setting" or not items[0].state_label):
        return "leaves out the number it is about"
    if claim.type == "hypothesis" and found:
        return "a possible explanation may not contain numbers"
    for word in lex.number_words:
        if has_term(text, word):
            return f"spells out a number: {word!r}"
    for value, decimals in found:
        if not any(_number_backed(value, decimals, i, lex) for i in items):
            return f"the number {value:g} is not in its evidence"
    return None


def _number_backed(value: float, decimals: int, item: EvidenceItem, lex) -> bool:
    if item.shown is not None and decimals >= item.decimals - 1:
        # Coarser rounding is fine by one digit: 26.4 may be written as 26.
        for candidate in {item.shown, abs(item.shown) if item.metric == "trend" else item.shown}:
            if abs(value - round(candidate, decimals)) < 1e-9:
                return True
    exact = []
    if item.window_s:
        exact += [item.window_s, item.window_s / 60, item.window_s / 3600]
    if item.kind == "profile":
        exact += [n for n, _ in numbers_in(item.text, lex)]
    return any(abs(value - e) < 1e-9 for e in exact)


def _direction_words(text: str, items: list[EvidenceItem], lex) -> str | None:
    backed = {i.direction for i in items if i.direction}
    for direction, words in (("rising", lex.rising_words), ("falling", lex.falling_words),
                             ("no_clear_trend", lex.steady_words)):
        if direction not in backed and has_any(text, words):
            return f"says something is {direction.replace('_', ' ')} without a trend that shows it"
    return None


def _zones(claim: Claim, text: str, items: list[EvidenceItem], pack: EvidencePack, inv: Inventory) -> str | None:
    cited = {i.zone_label for i in items if i.zone_label}
    named = {z.label for z in inv.zones.values() if has_term(text, z.label)}
    if named - cited:
        return f"names {', '.join(sorted(named - cited))}, which its evidence is not about"
    in_play = {i.zone_label for i in pack.items if i.zone_label}
    if claim.type in ("measurement", "derived", "trend") and len(in_play) > 1 and not named:
        return "does not say which room it is about"
    return None


def _off_topic(claim: Claim, items: list[EvidenceItem], policy: Policy) -> str | None:
    """A possible cause must name what it explains. Otherwise it is free text with a citation stuck on."""
    lex, words = policy.lexicon, set()
    for i in items:
        q = lex.quantities.get(i.quantity)
        for source in [q, *(lex.quantities[d] for d in q.derived_from)] if q else []:
            words |= {*source.terms, *source.hints}
        if i.kind == "occupant_report":
            words |= {t for r in lex.occupant_reports.values() if r.label == i.text for t in r.terms}
        if i.kind == "visual":
            words |= set(lex.photo_words)
    return None if has_any(normalise(claim.text), words) else "does not say what it is explaining"


def _not_a_cause(claim: Claim, policy: Policy) -> str | None:
    """"X may be Y because Z": the doubt comes first, so an order with a reason added does not pass."""
    words = _words(claim.text)
    hedge = next((n for n, w in enumerate(words) if w in policy.lexicon.hedges), None)
    if hedge is None:
        return "states a possible cause as a fact"
    links = [n for n, w in enumerate(words) if w in policy.lexicon.cause_words]
    if not links:
        return "does not give a cause"
    first_reason = min((n for n, w in enumerate(words) if w in ("because", "so", "since", "if")), default=len(words))
    return None if hedge < first_reason else "states a possible cause as a fact"


def _unseen(claim: Claim, items: list[EvidenceItem], policy: Policy) -> str | None:
    """"... because the window is open" states something as a fact. Without a photo it needs a doubt of its own."""
    if any(i.kind == "visual" for i in items):
        return None
    words = _words(claim.text)
    named = next((w for w in words if w in policy.lexicon.photo_words), None)
    doubts = sum(w in policy.lexicon.hedges for w in words)
    return f"says something about the {named} that nothing here has seen" if named and doubts < 2 else None


def _blames(claim: Claim) -> str | None:
    """People warm a room and make it humid by being there. What they did or should have done is not ours to guess."""
    words = _words(claim.text)
    for n, w in enumerate(words):
        if w in PEOPLE:
            next_verb = next((v for v in words[n + 1:n + 8] if v not in FILLERS), None)
            if next_verb not in BODIES_DO:
                return "says what people do, which no sensor shows"
    return None


def _setting(text: str, items: list[EvidenceItem]) -> str | None:
    """A set temperature is what someone asked for. It must not read like a measurement of the room."""
    settings = [i for i in items if i.kind == "setting"]
    if settings and not has_any(text, ("is set to", "is set at")):       # and never "I set it to"
        return "does not say plainly what the temperature is set to"
    for i in settings:
        for word in ("cooling", "heating"):
            if has_term(text, word) and word not in (i.state_label or ""):
                return f"says the equipment is {word}, which its evidence does not show"
    return None


def _equipment(claim: Claim, text: str, items: list[EvidenceItem], policy: Policy) -> str | None:
    """Advice hides easily in other sentences, or in text about a different action."""
    if claim.type == "hypothesis":
        return None
    own = set(policy.actions.actions[claim.action_id].terms) if claim.type == "recommendation" else set()
    own |= {t for a in policy.actions.actions.values() for t in a.terms for i in items
            if i.kind == "setting" and has_term(i.state_label or "", t)}
    for i in items:                      # "Laundry room" is a place, not advice about laundry
        if i.zone_label:
            text = re.sub(rf"\b{re.escape(i.zone_label)}\b", " ", text, flags=re.IGNORECASE)
    for action in policy.actions.actions.values():
        for term in action.terms:
            if term not in own and has_term(text, term):
                return f"mentions {term!r}, which this claim is not about"
    return None


# ---------------------------------------------------------------------------- G11

def _add_missing_abstentions(result: GateResult, pack: EvidencePack, policy: Policy) -> None:
    said = {
        i.quantity for d in result.decisions if d.rendered and d.claim.type == "unavailable"
        for i in (pack.get(h) for h in d.claim.evidence)}
    for q in pack.must_abstain_on:
        if q in said:
            continue
        item = next((i for i in pack.items if i.kind == "unavailable" and i.quantity == q), None)
        if item is None:
            continue
        claim = Claim(type="unavailable", text=item.reason, evidence=[item.handle], quantity=q, reason=item.reason)
        result.decisions.append(Decision(
            status="accept_templated", rule="G11", detail="added by the gate", claim=claim,
            added_by_gate=True, rendered=render(claim, item.reason, [item], pack, policy)))


# ---------------------------------------------------------------------------- G14

def _add_passages(result: GateResult, pack: EvidencePack, policy: Policy) -> None:
    """A passage of a manual is always shown word for word with its page, and never while somebody may be in danger."""
    if pack.gas_alert_active or pack.fixed_steps:
        return
    for item in pack.items:
        if item.kind == "document" and item.page is not None and item.text:
            claim = Claim(type="document", text=item.text[:400], evidence=[item.handle])
            result.decisions.append(Decision(
                status="accept_templated", rule="G14", detail="added by the gate", claim=claim, added_by_gate=True,
                rendered=render(claim, template_text(claim, item, policy), [item], pack, policy)))
