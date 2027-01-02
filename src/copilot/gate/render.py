"""Fixed wording for each kind of claim. Pure functions."""

from __future__ import annotations

from copilot.contracts import (
    Claim, EvidenceItem, EvidencePack, GateResult, RenderedClaim,
)
from copilot.policy import Policy
from copilot.policy.text import has_any, normalise, unit_label

ORDER = ("unavailable", "measurement", "derived", "trend", "visual", "document", "hypothesis", "recommendation")

NOTES = {
    "hypothesis": "Possible explanation, not verified",
    "visual": "Seen in photo, not measured",
    "document": "Word for word from a document. It may not be about your equipment",
}


SURE = {"sure": "Quite sure.", "fairly": "Fairly sure.", "unsure": "Not sure. The sensor may be wrong."}


def how_sure(certainty: str | None, low: float | None, high: float | None, unit: str | None, policy: Policy) -> str | None:
    """Our own wording, from our own network's numbers. No model writes this."""
    if certainty is None:
        return None
    if low is None or high is None:
        return SURE[certainty]
    decimals = 1 if unit == "degC" else 0
    return f"{SURE[certainty]} Most likely between {low:.{decimals}f} and {format_value(high, unit, decimals, policy)}."


def format_value(value: float, unit: str | None, decimals: int, policy: Policy) -> str:
    label = unit_label(unit, policy.lexicon)
    number = f"{value:.{decimals}f}"
    if float(number) == 0:
        number = number.lstrip("-")
    return f"{number}{label}" if label == "%" else f"{number} {label}".strip()


def template_text(claim: Claim, item: EvidenceItem, policy: Policy) -> str:
    """The safe sentence for a claim. Everything in it comes from evidence or config."""
    if claim.type == "unavailable":
        return item.reason
    if claim.type == "recommendation":
        return policy.actions.actions[claim.action_id].text
    if claim.type == "document":
        # A manual may say "it is safe to ...". We never put such words on a screen, so then only the page is named.
        if has_any(normalise(item.text), policy.lexicon.banned_phrases):
            return f"“{item.label}”, page {item.page}, is about this."
        return f"“{item.label}”, page {item.page}: “{item.text}”"
    if claim.type == "visual":
        return f"The photo appears to show {policy.lexicon.visual_categories[claim.quantity]}."

    if item.kind == "setting":
        shown = format_value(item.shown, item.unit, item.decimals, policy)
        doing = f", and {item.state_label[0].lower()}{item.state_label[1:-1]}" if item.state_label else ""
        return f"{item.zone_label} is set to {shown}{doing}."

    subject = policy.subject(item.quantity, item.zone_label)
    if item.state_label:
        return f"{subject}: {item.state_label}."
    if claim.type == "trend":
        minutes = f"over the last {round(item.window_s / 60)} min"
        if item.direction == "no_clear_trend":
            return f"{subject} shows no clear trend {minutes}."
        verb = "rose" if item.direction == "rising" else "fell"
        return f"{subject} {verb} by about {format_value(abs(item.value), item.unit, item.decimals, policy)} {minutes}."
    shown = format_value(item.value, item.unit, item.decimals, policy)
    if item.kind == "measured" and item.certainty == "unsure":
        return f"The sensor says that {subject[0].lower()}{subject[1:]} is {shown}, but I am not sure that is right."
    if item.metric in ("mean", "min", "max"):
        word = {"mean": "averaged", "min": "was at its lowest at", "max": "was at its highest at"}[item.metric]
        return f"{subject} {word} {shown} over the last {round(item.window_s / 60)} min."
    return f"{subject} is {shown}."


def render(claim: Claim, text: str, items: list[EvidenceItem], pack: EvidencePack, policy: Policy) -> RenderedClaim:
    caveats: list[str] = []
    note = NOTES.get(claim.type)
    if claim.type == "recommendation":
        action = policy.actions.actions[claim.action_id]
        if action.caveat:
            caveats.append(action.caveat)
        if claim.action_id in pack.action_reasons:
            note = f"Because: {pack.action_reasons[claim.action_id]}"
    else:
        for item in items:
            caveats += [c for c in item.caveats if c not in caveats]
    text = text.replace("CO2", "CO₂").replace("PM2.5", "PM₂.₅")        # the gate reads them folded, people should not
    # Several sensors behind one statement: say how sure we are about the weakest.
    level = {"unsure": 2, "fairly": 1, "sure": 0}
    judged = [i for i in items if i.certainty] if claim.type in ("measurement", "derived", "trend") else []
    weakest = max(judged, key=lambda i: level[i.certainty], default=None)
    return RenderedClaim(type=claim.type, text=text, evidence=claim.evidence, caveats=caveats,
                         certainty=weakest.certainty if weakest else None,
                         how_sure=how_sure(weakest.certainty, weakest.low, weakest.high, weakest.unit, policy) if weakest else None,
                         note=note, quantity=claim.quantity,
                         minor=any(i.kind == "unavailable" and i.metric == "trend" for i in items))


def ordered(result: GateResult) -> list[RenderedClaim]:
    """What the user sees: limits first, then facts, explanations and advice."""
    return sorted(result.rendered, key=lambda c: ORDER.index("trend") if c.minor else ORDER.index(c.type))
