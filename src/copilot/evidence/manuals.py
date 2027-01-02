"""Search in manuals. Pure: text of pages in, the page and the passage that fit a question out, or nothing.

No model writes anything here. A passage is quoted word for word, with its page, so a person can look it up.
The numbers in manuals.json were learned from questions about other manuals (python -m eval.manuals fit).
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import resources

import numpy as np

K1, B = 1.2, 0.6
PASSAGE_WORDS = 45
WORD = re.compile(r"[a-z]+(?:'[a-z]+)?|\d+(?:[.,]\d+)*")
STOP = frozenset("""a an the is are was were be been being to of in on at for and or do does did i you he she it its they them their this that these
those what how when where which who whom why whose can could should shall will would may might must my your our with from into if by as we there here
have has had not no any some about tell me please so then than too also just don't doesn't isn't can't won't i'm it's what's there's
happen happens want need know get let like mean means kind many much""".split())
FEATURES = ("page", "heading", "passage", "pair", "page_cover", "passage_cover", "short")


def stem(word: str) -> str:
    """Brings forms of one word together: filters, filter, filtering. Rough on purpose, and the same on both sides."""
    if word[0].isdigit() or len(word) < 4:
        return word
    w = word.removesuffix("'s").replace("'", "")
    for end, new in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("edly", ""), ("ed", ""), ("ation", "at"), ("ions", ""), ("ion", ""),
                     ("ments", ""), ("ment", ""), ("ers", ""), ("er", ""), ("ly", ""), ("es", ""), ("s", "")):
        if w.endswith(end) and len(w) - len(end) >= 3 and not (end == "s" and w.endswith(("ss", "us", "is"))):
            w = w[:-len(end)] + new
            break
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "sl":
        w = w[:-1]
    if len(w) > 3 and w[-1] in "ey":
        w = w[:-1]
    return w


def words(text: str) -> list[str]:
    return WORD.findall(text.lower().replace("’", "'"))


def terms(text: str) -> list[str]:
    return [stem(w) for w in words(text) if w not in STOP]


def is_heading(line: str) -> bool:
    n = len(line.split())
    return 0 < n <= 9 and line[-1] not in ".,;:!)" and any(c.isalpha() for c in line) and (line[0].isupper() or line[0].isdigit())


def passages(lines: Sequence[str]) -> list[tuple[str, str]]:
    """(heading, text) pieces of about 45 words. A new heading starts a new piece."""
    out: list[tuple[str, str]] = []
    heading, piece, fresh = "", [], False
    def close():
        if piece:
            out.append((heading, " ".join(piece)))
            piece.clear()
    for line in lines:
        if is_heading(line) and not (piece and piece[-1][-1] == ","):
            if not fresh:
                close()
                heading = line
            else:
                heading = f"{heading} {line}" if len(heading.split()) < 12 else line
            fresh = True
            continue
        fresh = False
        parts = re.split(r"(?<=[.!?])\s+", line) if len(line.split()) > PASSAGE_WORDS else [line]
        for part in parts:
            if piece and sum(len(p.split()) for p in piece) + len(part.split()) > PASSAGE_WORDS:
                close()
            piece.append(part)
    if fresh:
        out.append((heading, ""))
    close()
    return out


@dataclass(frozen=True)
class Page:
    manual: str
    number: int                  # counted from 1 in the file, as a PDF reader counts
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Found:
    manual: str
    page: int
    heading: str
    text: str
    score: float
    sure: float                  # 0 to 1: how likely this page answers it


@dataclass(frozen=True)
class Quote:
    """What the library hands out: a passage, where it stands, and other pages worth a look."""
    manual_id: int
    title: str
    page: int
    heading: str
    text: str
    more: list[int]
    sure: float

    @property
    def good(self) -> bool:
        return self.sure >= MODEL["least"]


@dataclass(frozen=True)
class Manuals:
    """The documents that one person may see."""
    titles: list[str]
    search: Callable[[str], Quote | None]


@dataclass
class _Field:
    """One word count table: documents by terms, as lists for the words that are asked."""
    lengths: np.ndarray
    postings: dict[str, tuple[np.ndarray, np.ndarray]]

    @classmethod
    def of(cls, docs: list[list[str]]) -> _Field:
        raw: dict[str, list[tuple[int, int]]] = {}
        for i, d in enumerate(docs):
            for t, n in Counter(d).items():
                raw.setdefault(t, []).append((i, n))
        return cls(np.array([len(d) for d in docs], float),
                   {t: (np.array([i for i, _ in v]), np.array([n for _, n in v], float)) for t, v in raw.items()})

    def bm25(self, weights: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
        """(score, share of the weight that is present) for every document."""
        score, cover = np.zeros(len(self.lengths)), np.zeros(len(self.lengths))
        norm = K1 * (1 - B + B * self.lengths / max(1.0, self.lengths.mean()))
        for t, w in weights.items():
            if t in self.postings:
                i, n = self.postings[t]
                score[i] += w * n * (K1 + 1) / (n + norm[i])
                cover[i] += w
        return score, cover


@dataclass
class Index:
    pages: list[Page]

    def __post_init__(self):
        self.pieces = [(p, h, t) for p, page in enumerate(self.pages) for h, t in passages(page.lines)]
        page_terms = [terms(" ".join(p.lines)) for p in self.pages]
        self.of_page = np.array([p for p, _, _ in self.pieces], int)
        self._pages, self._heads = _Field.of(page_terms), _Field.of([terms(" ".join(x for x in p.lines if is_heading(x))) for p in self.pages])
        self._pieces = _Field.of([terms(f"{h} {t}") for _, h, t in self.pieces])
        self._pairs = [set(zip(t, t[1:], strict=False)) for t in page_terms]
        n = len(self.pages)
        self.idf = {t: math.log(1 + (n - len(i) + 0.5) / (len(i) + 0.5)) for t, (i, _) in self._pages.postings.items()}
        self.unknown = math.log(1 + (n + 0.5) / 0.5)
        self.short = np.exp(-self._pages.lengths / 40)

    def features(self, question: str) -> tuple[np.ndarray, np.ndarray] | None:
        """For each page the numbers of FEATURES, and its best piece."""
        asked = list(dict.fromkeys(terms(question)))
        if not asked or not self.pieces:
            return None
        weight = {t: self.idf.get(t, self.unknown) for t in asked}
        total = sum(weight.values())
        page, page_cover = self._pages.bm25(weight)
        head, _ = self._heads.bm25(weight)
        piece, piece_cover = self._pieces.bm25(weight)
        n = len(self.pages)
        best_piece, best_cover, where = np.zeros(n), np.zeros(n), np.full(n, -1)
        np.maximum.at(best_piece, self.of_page, piece)
        np.maximum.at(best_cover, self.of_page, piece_cover)
        # A bare heading is worth nothing as a quote, so a piece with text comes first.
        order = np.lexsort((piece, np.array([bool(t) for _, _, t in self.pieces])))
        where[self.of_page[order]] = order                   # the last one written is the best one
        pairs = list(zip(terms(question), terms(question)[1:], strict=False))
        pair = np.array([sum(p in have for p in pairs) for have in self._pairs], float) / max(1, len(pairs))
        return np.stack([page / total, head / total, best_piece / total, pair, page_cover / total, best_cover / total,
                         self.short], 1), where

    def search(self, question: str, limit: int = 3, least: float | None = None) -> list[Found]:
        """The pages that fit best, the best first. Empty when nothing fits well enough: no page is better than a wrong one."""
        got = self.features(question)
        if got is None:
            return []
        x, where = got
        score = np.where(where >= 0, x @ np.array(MODEL["rank"]), -np.inf)     # a page without text answers nothing
        order = np.argsort(-score, kind="stable")[:max(limit, 2)]
        sure = sureness(x, score, order)
        if sure < (MODEL["least"] if least is None else least):
            return []
        out = []
        for i in order[:limit]:
            if where[i] < 0:
                break
            _, heading, text = self.pieces[where[i]]
            out.append(Found(self.pages[i].manual, self.pages[i].number, heading, text, float(score[i]), sure if i == order[0] else 0.0))
        return out


def sureness(x: np.ndarray, score: np.ndarray, order: np.ndarray) -> float:
    z = float(np.dot(MODEL["sure"], sure_inputs(x, score, order)))
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def sure_inputs(x: np.ndarray, score: np.ndarray, order: np.ndarray) -> np.ndarray:
    top = x[order[0]]
    second = score[order[1]] if len(order) > 1 and np.isfinite(score[order[1]]) else 0.0
    return np.array([1.0, *top[:6], score[order[0]] - second])


def _load() -> dict:
    try:
        return json.loads(resources.files("copilot.evidence").joinpath("manuals.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"rank": [1.0] * len(FEATURES), "sure": [0.0] * 8, "least": 0.0}


MODEL = _load()
