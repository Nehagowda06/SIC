"""Works out what a question is about. Word lists only, so it is predictable."""

from __future__ import annotations

from dataclasses import dataclass, field

from copilot.contracts import Inventory, Lexicon
from copilot.policy.text import has_any, has_term, named_quantities, normalise, says, without

# Asked about, but not something any sensor could answer.
OUR_LIMITS = ("room_without_sensors", "command", "off_topic", "not_in_manuals")


@dataclass
class Route:
    quantities: list[str] = field(default_factory=list)    # measurable here, and asked about
    abstain_on: list[str] = field(default_factory=list)    # asked about, not measurable here
    reports: list[str] = field(default_factory=list)       # what the occupant says they feel
    zones: list[str] = field(default_factory=list)
    zone_named: bool = False
    general: bool = False                                  # nothing specific was asked
    wants_trend: bool = False
    trend_optional: bool = False                           # nobody asked, so do not mention a missing one
    wants_advice: bool = False
    stats: list[str] = field(default_factory=list)
    follows: bool = False                                  # its subject came from the question before
    no_sensors: list[str] = field(default_factory=list)    # rooms asked about that have none: "in the kitchen"


def measurable(inventory: Inventory, lexicon: Lexicon, zones: list[str]) -> set[str]:
    """Quantities some channel in these zones may claim, plus those derivable from them."""
    direct = {q for d in inventory.devices if d.zone_id in zones for c in d.channels for q in c.may_claim}
    # A quantity without any words, such as a point in an air unit or the counter of a meter, is no answer to anybody.
    direct = {q for q in direct if q not in lexicon.quantities or lexicon.quantities[q].terms or lexicon.quantities[q].hints}
    direct |= {"set_temperature" for c in inventory.controls if c.zone_id in zones}
    return direct | {
        qid for qid, q in lexicon.quantities.items()
        if q.derived_from and set(q.derived_from) <= direct
    }


def _rooms(text: str, inventory: Inventory, lexicon: Lexicon) -> tuple[list[str], list[str]]:
    """The rooms a question names: those we have, and those we have no sensors in."""
    named, missing = [], []
    for z, cfg in inventory.zones.items():
        if has_term(text, cfg.label):
            named.append(z)
    for z in named:
        text = without(text, inventory.zones[z].label)
    for term, kind in sorted(((t, k) for k in lexicon.rooms for t in k), key=lambda x: -len(x[0])):
        if has_term(text, term):
            text = without(text, term)
            same = [z for z, cfg in inventory.zones.items() if has_any(normalise(cfg.label), kind)]
            named += [z for z in same if z not in named]
            if not same:
                missing.append(f"in the {term}")
    # "It is cold outside, should I open a window?" is about the home.
    if has_any(text, lexicon.outside_terms) and not has_any(text, lexicon.advice_terms):
        missing.append("outside")
    return [z for z in inventory.zones if z in named], missing


def _is_command(text: str, lexicon: Lexicon) -> bool:
    return (has_any(text, lexicon.command_terms) and not has_any(text, lexicon.asking_terms)
            and text.lower().split()[0] not in lexicon.question_words)


FOLLOW_UP_WORDS = 8        # longer than this, and a question stands on its own


def _leans_on(text: str, r: Route, asked: set[str], before: Route | None, lexicon: Lexicon) -> bool:
    return (before is not None and not asked and not r.reports and len(text.split()) <= FOLLOW_UP_WORDS
            and (r.zone_named or has_any(text, lexicon.follow_up_terms))
            and not has_any(text, lexicon.advice_terms))


def route(question: str, inventory: Inventory, lexicon: Lexicon, before: Route | None = None,
          photo: bool = False) -> Route:
    """`before` is what the previous question on the same screen was about: "And the bedroom?" """
    text = normalise(question)
    r = Route()
    named_zones, r.no_sensors = _rooms(text, inventory, lexicon)
    r.zone_named = bool(named_zones)
    # Asked only about rooms we cannot see: describing the others instead would mislead.
    r.zones = named_zones or ([] if r.no_sensors else list(inventory.zones))
    available = measurable(inventory, lexicon, r.zones)
    installed = measurable(inventory, lexicon, list(inventory.zones))

    asked = set(named_quantities(text, lexicon))
    # An everyday word may point to several quantities. If one of them is measured
    # here, that answers it. The rest are not worth an "I cannot say", except for
    # the ones no sensor may ever claim, such as "is it safe?".
    for hint in {h for q in lexicon.quantities.values() for h in q.hints}:
        if not has_term(text, hint):
            continue
        pointed = [qid for qid, q in lexicon.quantities.items() if hint in q.hints]
        asked |= {q for q in pointed if lexicon.quantities[q].never}
        # Otherwise abstain once: on what another room measures, or on the closest match.
        asked |= (set(pointed) & available) or (set(pointed) & installed) or set(pointed[:1])

    # "The gas sensor" is the name of two quantities, and a home has one of them. The one it has answers.
    asked -= {part for q in asked & available for part in lexicon.quantities[q].name_includes} - available

    for rid, report in lexicon.occupant_reports.items():
        if says(text, report):
            r.reports.append(rid)
            asked |= set(report.related) & available
            asked |= set(report.unmeasured)

    # "Is the heating working?" is about what was set, and if it helps.
    if has_any(text, lexicon.equipment_terms) and "set_temperature" in available and not _is_command(text, lexicon):
        asked.add("set_temperature")

    if r.no_sensors:
        if not named_zones:
            asked -= installed           # "no sensors there" already says why
        asked.add("room_without_sensors")
    if _is_command(text, lexicon):
        asked.add("command")

    if _leans_on(text, r, asked, before, lexicon):
        r.follows = True
        if not named_zones:
            r.zones, r.zone_named = [z for z in before.zones if z in inventory.zones] or r.zones, before.zone_named
            available = measurable(inventory, lexicon, r.zones)
        if not before.general:
            asked = {*before.quantities, *before.abstain_on}
        r.wants_trend = before.wants_trend
    # "Is my baby okay?" must not be answered with normal readings: they would sound like a yes.
    elif not asked and not r.reports and not photo and not r.zone_named and (
            has_any(text, lexicon.people) or not has_any(text, (*lexicon.home_terms, *lexicon.advice_terms))):
        asked.add("off_topic")

    order = list(lexicon.quantities)
    r.quantities = sorted(asked & available, key=order.index)
    r.abstain_on = sorted(asked - available, key=order.index)
    # "Is the kitchen colder than the bedroom?": with no sensors in one, still tell about the other.
    r.general = not asked - ({"room_without_sensors"} if named_zones else set()) and not r.reports
    if r.general:
        r.quantities = sorted(available, key=order.index)
    r.wants_trend = r.wants_trend or has_any(text, lexicon.trend_terms)
    r.wants_advice = has_any(text, lexicon.advice_terms) or r.general or bool(r.reports)
    r.stats = [s for s, terms in lexicon.stat_terms.items() if has_any(text, terms)]
    return r
