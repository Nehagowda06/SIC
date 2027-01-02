"""Checks what a model wrote about an investigation. Pure and deterministic, like the gate for answers.

The model may choose, join and shorten findings. It may add no fact, drop no "not", and sound no surer than the points are:

  W1  the output matches the schema
  W2  it names sources that exist, not too many, and none twice
  W3  a cause sentence is about the best supported cause, rests on a finding that speaks for it, and is not written when the
      evidence favours none. What speaks against that cause is told as such, and nothing else is
  W4  the words split into one piece for each source, and each piece holds the words of its source, in their order. Only listed
      words may be added or left out (config/wording.yaml). If that fails, other sources are tried, and the right ones are named
  W5  a cause keeps the doubt that fits the points

What has to be said and is missing, the app adds in its own words. If the main sentence did not survive, all of it is the app's.
"""

from __future__ import annotations

import re
from functools import lru_cache
from itertools import combinations, permutations

from pydantic import ValidationError

from copilot.contracts import Finding, Investigation, InvestigationPlan
from copilot.contracts.work import CheckedSentence, Sentence, Sentences, Wording, WordingDecision, WordingRules
from copilot.policy.text import normalise

OPEN = "The evidence does not favour one cause."
TOKEN = re.compile(r"[-+]?\d+(?:[.:]\d+)*|°c|%|[^\W\d_]+", re.IGNORECASE)
ALLOWED = re.compile(r"[\w\s.,;:%°()'\"+/-]*")


def told(finding: Finding, rules: WordingRules) -> str:
    """A finding in the words that a model gets. What a device wrote itself is left out."""
    return rules.instead.get(finding.sign, finding.text)


def weight(finding: Finding, found: Investigation, plan: InvestigationPlan) -> int:
    """How much a finding says for the best supported cause. Below 0: against it."""
    first = found.causes[0]
    if finding.sign in ("was_cause", "did_not_help"):        # what repairs taught is about one cause, which the text names
        about = finding.text.startswith(f"{first.label}: ")
        return 0 if not about else 2 if finding.sign == "was_cause" else -4
    return plan.causes[first.cause].signs.get(finding.sign, 0) if first.cause in plan.causes else 0


def sources(found: Investigation, rules: WordingRules) -> dict[str, str]:
    """Handle -> text. Only the best supported cause has one, so no other can be named."""
    first = {} if found.verdict == "open" else {"C1": found.causes[0].label}
    return first | {f"F{n}": told(f, rules) for n, f in enumerate(found.findings, 1)}


# ---------------------------------------------------------------------- W4, W5

def tokens(text: str) -> list[str]:
    return [t.lower() for t in TOKEN.findall(re.sub(r"'s\b", "", normalise(text)).replace("°C", " °C "))]


@lru_cache(maxsize=2048)
def _source(text: str, cause: bool) -> tuple[tuple[str, int], ...]:
    """The words of a source, each with the number of its part. A finding has parts between commas. In a cause a comma may
    stand for an "or", so only what follows a colon is a part of its own."""
    out = []
    for part, piece in enumerate(re.split(r":(?!\d)" if cause else r"[,;:()](?!\d)", normalise(text))):
        out += [(t, part) for t in tokens(piece)]
    return tuple(out)


class _Words:
    def __init__(self, rules: WordingRules):
        self.filler, self.may_drop = rules.filler, rules.may_drop | rules.filler
        self.light = self.may_drop | rules.small
        self.same = {w: group[0] for group in rules.same for w in group}

    def equal(self, a: str, b: str) -> bool:
        return a == b or b == f"+{a}" or self.same.get(a, a) == self.same.get(b, b)


def _fits(words: list[str], pieces: list[tuple[tuple[str, int], ...]], cause_at: int | None, doubt: int | None, extra: set[int], w: _Words) -> bool:
    """Do the words run through all pieces, one after the other? `doubt` is the word that says how sure, and must lie in the piece
    of the cause. `extra` are the places of words that only this kind of sentence may add."""
    counts = [[t not in w.may_drop for t, _ in p] for p in pieces]
    # Enough must be left to mean something: the first part of a cause, or half of a finding.
    full = [[t not in w.light for t, _ in p] for p in pieces]
    needs = [sum(c for c, (_, part) in zip(cs, piece) if part == 0) if p == cause_at else (sum(cs) + 1) // 2
             for p, (cs, piece) in enumerate(zip(full, pieces))]

    @lru_cache(maxsize=None)
    def ok(i: int, p: int, j: int, used: int, doubted: bool) -> bool:
        """From word i on, with j words of piece p behind us, of which `used` were said."""
        piece = pieces[p]
        if j == len(piece) and used and used >= needs[p] and (p != cause_at or doubted):
            if i == len(words) if p + 1 == len(pieces) else ok(i, p + 1, 0, 0, False):
                return True
        if j < len(piece):
            begins = j > 0 and piece[j - 1][1] != piece[j][1] or j == 0 and p != cause_at
            if begins and ok(i, p, _next_part(piece, j), used, doubted):         # a whole part is left out
                return True
            if not counts[p][j] and ok(i, p, j + 1, used, doubted):
                return True
            if i < len(words) and i != doubt and w.equal(words[i], piece[j][0]) and ok(i + 1, p, j + 1, used + full[p][j], doubted):
                return True
        if i < len(words):
            if i == doubt:
                return p == cause_at and ok(i + 1, p, j, used, True)
            return (i in extra or words[i] in w.filler) and ok(i + 1, p, j, used, doubted)
        return False

    return ok(0, 0, 0, 0, False)


def _next_part(piece, j: int) -> int:
    k = j
    while k < len(piece) and piece[k][1] == piece[j][1]:
        k += 1
    return k


def _find(words: list[str], phrases: list[str]) -> list[tuple[int, int]]:
    """Where a phrase stands, longest first, never overlapping: (start, length)."""
    hits, taken = [], set()
    for phrase in sorted((p.split() for p in phrases), key=len, reverse=True):
        for i in range(len(words) - len(phrase) + 1):
            span = range(i, i + len(phrase))
            if words[i:i + len(phrase)] == phrase and not taken & set(span):
                hits.append((i, len(phrase)))
                taken |= set(span)
    return hits


def _wording(s: Sentence, given: dict[str, str], verdict: str, rules: WordingRules, w: _Words) -> tuple[str, str] | None:
    text = normalise(s.text)
    if not ALLOWED.fullmatch(text):
        return "W4", "has a character that does not belong in a sentence"
    if re.search(r"[.;]\s+\S", text):
        return "W4", "is more than one sentence"
    words, doubt = tokens(text), None
    if s.kind == "cause":
        sure = _find(words, rules.likely)
        maybe = [(i, n) for i, n in _find(words, rules.possible) if not (words[i] == "may" and i and words[i - 1].isdigit())]      # "3 May"
        wanted, other = (sure, maybe) if verdict == "likely" else (maybe, sure)
        if other or len(wanted) != 1:
            return "W5", f"does not say as it should how sure the app is: {verdict}"
        at, n = wanted[0]
        words[at:at + n], doubt = ["<doubt>"], at
    added = rules.link if s.kind == "cause" else rules.against if s.kind == "against" else []
    if s.kind == "against" and not _find(words, added):
        return "W3", "does not say that this speaks against the cause"
    extra = {i + k for i, n in _find(words, added) for k in range(n)}
    pieces = {h: _source(given[h], h == "C1") for h in s.uses}
    for order in permutations(s.uses):
        if _fits(words, [pieces[h] for h in order], order.index("C1") if "C1" in order else None, doubt, extra, w):
            return None
    return "W4", "says something else than its sources, or leaves out a word that matters"


# ------------------------------------------------------------------------ the gate

def check(raw: str | dict, found: Investigation, plan: InvestigationPlan, rules: WordingRules) -> Wording:
    try:
        parsed = Sentences.model_validate_json(raw) if isinstance(raw, str) else Sentences.model_validate(raw)
    except ValidationError as e:
        first = e.errors()[0]
        why = f"{'.'.join(str(p) for p in first['loc']) or 'output'}: {first['msg']}"
        return built_in(found, plan, rules).model_copy(update={"schema_ok": False, "decisions": [WordingDecision(text="", rule="W1", detail=why)]})
    given, w = sources(found, rules), _Words(rules)
    weights = {f"F{n}": weight(f, found, plan) for n, f in enumerate(found.findings, 1)}
    kept, decisions, said = [], [], set()
    for n, s in enumerate(parsed.sentences):
        fail = _sources(s, n, given, weights, said, rules) or _wording(s, given, found.verdict, rules, w)
        if fail and fail[0] == "W4" and (right := _right_sources(s, n, given, weights, said, found.verdict, rules, w)):
            s, fail = right, None
        decisions.append(WordingDecision(text=s.text[:300], uses=s.uses, rule=fail and fail[0], detail=fail and fail[1]))
        if fail is None:
            text = normalise(s.text).rstrip(" .,;:")
            kept.append((s.kind, CheckedSentence(text=f"{text[0].upper()}{text[1:]}.", uses=s.uses, by="model")))
            said |= set(s.uses)
    main = [s for kind, s in kept if kind == ("found" if found.verdict == "open" else "cause")]
    if not main:
        return built_in(found, plan, rules).model_copy(update={"decisions": decisions})
    own = [CheckedSentence(text=OPEN, uses=[], by="app")] if found.verdict == "open" else []
    return Wording(sentences=[*own, *(s for _, s in kept), *_missing(found, weights, said, rules)], by_model=True, decisions=decisions)


def _sources(s: Sentence, n: int, given: dict[str, str], weights: dict[str, int], said: set[str], rules: WordingRules) -> tuple[str, str] | None:
    if n >= rules.max_sentences:
        return "W2", "too many sentences"
    if not s.uses or len(s.uses) > rules.max_sources or len(set(s.uses)) != len(s.uses):
        return "W2", "names no source, or too many"
    if unknown := [h for h in s.uses if h not in given]:
        return "W2", f"no such source: {', '.join(unknown)}"
    if said & set(s.uses):
        return "W2", "says the same again"
    findings = [h for h in s.uses if h != "C1"]
    if s.kind == "cause":
        if "C1" not in s.uses:
            return "W3", "is not about the best supported cause"
        if not findings or any(weights[h] <= 0 for h in findings):
            return "W3", "does not rest on findings that speak for this cause"
    elif "C1" in s.uses:
        return "W3", "names a cause where only findings belong"
    elif s.kind == "found" and "C1" in given and any(weights[h] < 0 for h in findings):
        return "W3", "does not say that this speaks against the cause"
    elif s.kind == "against" and any(weights[h] >= 0 for h in findings):
        return "W3", "calls something a sign against the cause that is none"
    return None


def _right_sources(s: Sentence, n: int, given: dict[str, str], weights: dict[str, int], said: set[str], verdict: str, rules: WordingRules, w: _Words) -> Sentence | None:
    """A model often uses two findings and names one. Its text must be made of findings anyway, so the app looks up which."""
    words = set(tokens(s.text))
    near = [h for h in weights if 2 * len(words & (own := {t for t, _ in _source(given[h], False)} - w.light)) >= len(own)]
    first = ["C1"] if "C1" in s.uses else []
    for k in range(1, rules.max_sources - len(first) + 1):
        for some in combinations(near, k):
            other = s.model_copy(update={"uses": [*first, *some]})
            if _sources(other, n, given, weights, said, rules) is None and _wording(other, given, verdict, rules, w) is None:
                return other
    return None


# -------------------------------------------------------------------- our own words

def built_in(found: Investigation, plan: InvestigationPlan, rules: WordingRules) -> Wording:
    """The same without a model. Shown until a model has answered, and whenever its text fails."""
    weights = {f"F{n}": weight(f, found, plan) for n, f in enumerate(found.findings, 1)}
    given = sources(found, rules)
    if found.verdict == "open":
        first, strong = OPEN, [h for h in weights if found.findings[int(h[1:]) - 1].sign not in rules.always][:2]
    else:
        first = f"{'Most likely cause' if found.verdict == 'likely' else 'Possible cause'}: {_small(given['C1'])}."
        strong = sorted((h for h, x in weights.items() if x > 0), key=lambda h: -weights[h])[:2]
    out = [CheckedSentence(text=first, uses=["C1"] if found.verdict != "open" else [], by="app"), *(CheckedSentence(text=given[h], uses=[h], by="app") for h in strong)]
    return Wording(sentences=[*out, *_missing(found, weights, set(strong), rules)], by_model=False)


def _missing(found: Investigation, weights: dict[str, int], said: set[str], rules: WordingRules) -> list[CheckedSentence]:
    """What must not be left out: the strongest sign for the cause and against it, and that something is a recording."""
    given, out = sources(found, rules), []
    add = lambda h, before="": out.append(CheckedSentence(text=before + (_small(given[h]) if before else given[h]), uses=[h], by="app"))  # noqa: E731
    if found.verdict != "open":
        top = max(weights, key=lambda h: weights[h], default=None)
        if top and weights[top] > 0 and not any(weights[h] == weights[top] for h in said & set(weights)):
            add(top, "Speaks for it: ")
        low = min(weights, key=lambda h: weights[h], default=None)
        if low and weights[low] < 0 and not any(weights[h] == weights[low] for h in said & set(weights)):
            add(low, "Speaks against it: ")
    for n, f in enumerate(found.findings, 1):
        if f.sign in rules.always and f"F{n}" not in said:
            add(f"F{n}")
    return out


def _small(text: str) -> str:
    return text if text[1:2].isupper() else text[0].lower() + text[1:]


__all__ = ["built_in", "check", "sources", "weight"]
