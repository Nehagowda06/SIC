"""Finding quantities, units and numbers in text. Pure, and shared by router and gate."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from copilot.contracts import Lexicon, OccupantReport


def normalise(text: str) -> str:
    """Fold subscripts and look-alikes, and drop invisible characters."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = text.replace("\u2212", "-").replace("\u2013", "-").replace("\u2019", "'")
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=4096)
def _pattern(term: str, exact: bool) -> re.Pattern[str]:
    body = re.escape(normalise(term)).replace(r"\ ", r"[\s-]+")
    return re.compile(rf"(?<!\w){body}(?!\w)", 0 if exact else re.IGNORECASE)


def has_term(text: str, term: str, exact: bool = False) -> bool:
    """`text` must already be normalised."""
    return _pattern(term, exact).search(text) is not None


def has_any(text: str, terms) -> bool:
    return any(has_term(text, t) for t in terms)


def _slip(word: str, term: str) -> bool:
    """One letter too many or too few: "headach", "vomitting". Swapped letters do not count: "cooking" is not "choking"."""
    if len(term) < 7 or abs(len(word) - len(term)) != 1:
        return False
    long, short = (word, term) if len(word) > len(term) else (term, word)
    return any(long[:i] + long[i + 1:] == short for i in range(1, len(long)))


def says(text: str, report: OccupantReport) -> bool:
    """Does somebody report this? For the urgent ones a small typing error is forgiven. `text` is normalised."""
    first = text.lower().split()[0] if text else ""
    for phrase in report.unless:            # taken out, so that "I'm sick of this, I can't breathe" still counts
        text = without(text, phrase)
    if has_any(text, report.terms):
        return True
    if first in report.unless_first:
        return False
    if any(all(has_any(text, group) for group in groups) for groups in report.together):
        return True
    return report.urgent is not None and any(
        _slip(word, term) for word in re.findall(r"[a-z]{6,}", text.lower()) for term in report.terms if " " not in term)


def without(text: str, term: str) -> str:
    return _pattern(term, False).sub(" ", text)


def named_quantities(text: str, lexicon: Lexicon, hints: bool = False) -> list[str]:
    """Quantities mentioned by name, plus those merely hinted at when `hints` is set."""
    text = normalise(text)
    found = []
    for qid, q in lexicon.quantities.items():
        if (
            has_any(text, q.terms)
            or any(has_term(text, t, exact=True) for t in q.exact_terms)
            or (hints and has_any(text, q.hints))
        ):
            found.append(qid)
    return found


@lru_cache(maxsize=1024)
def _unit_pattern(form: str) -> re.Pattern[str]:
    # Digits may touch a unit ("40ppm"); letters may not ("lux" in "deluxe").
    return re.compile(rf"(?<![^\W\d_]){re.escape(normalise(form))}(?![^\W\d_])", re.IGNORECASE)


def units_in(text: str, lexicon: Lexicon) -> set[str]:
    text = normalise(text)
    return {
        unit
        for unit, forms in lexicon.unit_words.items()
        if any(f and _unit_pattern(f).search(text) for f in forms)
    }


def unit_label(unit: str | None, lexicon: Lexicon) -> str:
    if not unit:
        return ""
    forms = lexicon.unit_words.get(unit)
    return forms[0] if forms else unit


_NUMBER = re.compile(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)*")


def numbers_in(text: str, lexicon: Lexicon, ignore: tuple[str, ...] = ()) -> list[tuple[float, int]]:
    """(value, decimals written) for each number, leaving out names such as "CO2", "PM2.5" or a zone called "Room 2"."""
    text = normalise(text)
    names = [*ignore, *(t for q in lexicon.quantities.values() for t in q.terms if re.search(r"\d", t))]
    for name in sorted(names, key=len, reverse=True):
        text = _pattern(name, False).sub(" ", text)
    out = []
    for m in _NUMBER.finditer(text):
        token = m.group(0)
        if re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", token):
            token = token.replace(",", "")
        elif token.count(",") == 1 and "." not in token:
            token = token.replace(",", ".")
        try:
            out.append((float(token), len(token.partition(".")[2])))
        except ValueError:
            out.append((float("nan"), 0))  # unreadable, so it can never match evidence
    return out
