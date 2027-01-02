"""How well the app finds the right page in manuals it has never seen.

    python -m eval.manuals prepare <PM209.zip>   unpack the text (the pictures of the pages are not used)
    python -m eval.manuals fit                   learn the weights on 146 manuals and write evidence/manuals.json
    python -m eval.manuals dev                   check them on 21 other manuals, as often as we like. Never report this
    python -m eval.manuals new                   the 42 manuals that nothing was made on. Opened once
    python -m eval.manuals shelf                 the same 42, five and ten at a time. Added after "new", nothing was changed for it
    python -m eval.manuals pdf <folder>          22 real PDF guidebooks from MMLongBench-Doc, read by our own PDF reader

PM209 (Zhang et al., AAAI 2023, https://github.com/AIM3-RUC/MPMQA): people wrote questions while looking at one page of a
product manual. So other pages may hold the answer too and still count as wrong here.
"""

from __future__ import annotations

import ast
import json
import random
import re
import sqlite3
import sys
import zipfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from copilot.api.pdf_text import BadPdf, read_pdf
from copilot.evidence import manuals as M

DATA = Path("data/research/docs/pm209")
SPLITS = {"fit": "train", "dev": "val", "new": "test"}
# Written before the held-back manuals were opened.
GOALS = {"first_page": 0.90, "three_pages": 0.90, "other_manual_refused": 0.95, "own_answered": 0.75}

Manual = list[dict]


def prepare(archive: str) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for split in SPLITS.values():
            manuals: dict[str, Manual] = {}
            with z.open(f"PM209/data/{split}.jsonl") as lines:
                for line in lines:
                    d = json.loads(line)
                    name, page = d["id"].rsplit("_", 1)
                    blocks = [[b["structure"], " ".join(o["word"] for o in b.get("ocr_info", []))] for b in d["bounding_boxes"]]
                    manuals.setdefault(name, []).append({
                        "page": int(page), "blocks": [b for b in blocks if b[1].strip()],
                        "qa": [[q["question"]["text"], q["answer"]["text"]] for q in d.get("qa_data", [])]})
            for pages in manuals.values():
                pages.sort(key=lambda p: p["page"])
            (DATA / f"{split}.json").write_text(json.dumps(manuals), encoding="utf-8")


def load(split: str) -> dict[str, Manual]:
    return json.loads((DATA / f"{SPLITS[split]}.json").read_text(encoding="utf-8"))


def index(manual: Manual) -> M.Index:
    return M.Index([M.Page("m", p["page"], tuple(b[1] for b in p["blocks"])) for p in manual])


def asked(manual: Manual) -> list[tuple[int, str]]:
    return [(k, q[0]) for k, p in enumerate(manual) for q in p["qa"]]


# ------------------------------------------------------------------------ learning

def learn_rank(manuals: dict[str, Manual], most: int = 180) -> np.ndarray:
    """Weights that put the right page above the others of the same manual."""
    rng, data = random.Random(0), []
    for manual in manuals.values():
        ix, questions = index(manual), asked(manual)
        for k, q in rng.sample(questions, min(most, len(questions))):
            got = ix.features(q)
            if got is None:
                continue
            x = got[0]
            some = np.argsort(-x[:, :6].sum(1))[:25]
            some = some if k in some else np.append(some, k)
            data.append((x[some], int(np.flatnonzero(some == k)[0])))
    n = max(len(x) for x, _ in data)
    X, mask, y = np.zeros((len(data), n, len(M.FEATURES))), np.full((len(data), n), -1e9), np.array([k for _, k in data])
    for i, (x, _) in enumerate(data):
        X[i, :len(x)], mask[i, :len(x)] = x, 0

    def slope(w):
        s = X @ w + mask
        p = np.exp(s - s.max(1, keepdims=True))
        p /= p.sum(1, keepdims=True)
        return (np.einsum("ij,ijk->k", p, X) - X[np.arange(len(y)), y].sum(0)) / len(y) + 1e-4 * w
    return _descend(slope, np.ones(len(M.FEATURES)), 400, 0.3)


def learn_sure(manuals: dict[str, Manual], rank: np.ndarray, most: int = 120) -> np.ndarray:
    """How likely the first page is right: against wrong pages, and against questions about another manual."""
    X, y = [], []
    for ix, k, q in mixed(manuals, most):
        got = ix.features(q)
        if got is None:
            continue
        score = got[0] @ rank
        order = np.argsort(-score, kind="stable")[:2]
        X.append(M.sure_inputs(got[0], score, order))
        y.append(k is not None and order[0] == k)
    X, y = np.array(X), np.array(y, float)
    return _descend(lambda b: X.T @ (1 / (1 + np.exp(-X @ b)) - y) / len(y) + 1e-4 * b, np.zeros(X.shape[1]), 3000, 0.05)


def _descend(slope, w: np.ndarray, steps: int, rate: float) -> np.ndarray:
    m = v = 0.0
    for t in range(1, steps + 1):
        g = slope(w)
        m, v = 0.9 * m + 0.1 * g, 0.99 * v + 0.01 * g * g
        w = w - rate * (m / (1 - 0.9 ** t)) / (np.sqrt(v / (1 - 0.99 ** t)) + 1e-9)
    return w


def mixed(manuals: dict[str, Manual], most: int | None = None):
    """Each question twice: to its own manual, and to another one that was not written for it (page None)."""
    rng, names = random.Random(1), sorted(manuals)
    indexes = {n: index(manuals[n]) for n in names}
    for name in names:
        questions = asked(manuals[name])
        if most and len(questions) > most:
            questions = rng.sample(questions, most)
        for k, q in questions:
            other = rng.choice([n for n in names if n != name])
            yield indexes[name], k, q
            yield indexes[other], None, q


# ----------------------------------------------------------------------- measuring

def plain_search(manual: Manual) -> sqlite3.Connection:
    """The ordinary full-text search that comes with SQLite, headings counted twice."""
    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE f USING fts5(page UNINDEXED, title, body, tokenize='porter unicode61')")
    db.executemany("INSERT INTO f VALUES (?, ?, ?)", [
        (k, " ".join(b[1] for b in p["blocks"] if b[0] == "Title"), " ".join(b[1] for b in p["blocks"])) for k, p in enumerate(manual)])
    return db


def ask_plain(db: sqlite3.Connection, question: str) -> list[int]:
    asked_words = [w for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in M.STOP]
    if not asked_words:
        return []
    return [r[0] for r in db.execute("SELECT page FROM f WHERE f MATCH ? ORDER BY bm25(f, 0, 2.0, 1.0) LIMIT 3",
                                     (" OR ".join(f'"{w}"' for w in asked_words),))]


def share(values: list[bool]) -> float:
    return round(sum(values) / max(1, len(values)), 4)


def interval(by_manual: dict[str, list[bool]]) -> list[float]:
    """95% interval from drawing whole manuals again and again: questions about one manual are alike."""
    rng, groups = random.Random(2), [(sum(v), len(v)) for v in by_manual.values()]
    draws = sorted(sum(a for a, _ in s) / sum(n for _, n in s) for s in (rng.choices(groups, k=len(groups)) for _ in range(2000)))
    return [round(draws[50], 3), round(draws[1949], 3)]


def measure(manuals: dict[str, Manual]) -> dict:
    first, three, plain1, plain3, by = [], [], [], [], defaultdict(list)
    for name, manual in manuals.items():
        ix, db = index(manual), plain_search(manual)
        pages = [p["page"] for p in manual]
        for k, q in asked(manual):
            got = [f.page for f in ix.search(q, 3, least=-1)]
            first.append(got[:1] == [pages[k]])
            three.append(pages[k] in got)
            by[name].append(first[-1])
            got = ask_plain(db, q)
            plain1.append(got[:1] == [k])
            plain3.append(k in got)
    own, right, right3, refused = [], [], [], []
    for ix, k, q in mixed(manuals):
        found = ix.search(q, 3)
        if k is None:
            refused.append(not found)
            continue
        own.append(bool(found))
        if found:
            right.append(found[0].page == ix.pages[k].number)
            right3.append(ix.pages[k].number in [f.page for f in found])
    return {
        "manuals": len(manuals), "pages": sum(len(m) for m in manuals.values()), "questions": len(first),
        "app": {"first_page": share(first), "first_page_95": interval(by), "three_pages": share(three)},
        "plain_search": {"first_page": share(plain1), "three_pages": share(plain3)},
        "when_it_may_refuse": {"own_answered": share(own), "answered_first_page_right": share(right),
                               "answered_right_in_three": share(right3), "other_manual_refused": share(refused)},
    }


def measure_shelf(manuals: dict[str, Manual], size: int, most: int = 1500) -> dict:
    """Several manuals at once, as in a real building. The app takes the page it is most sure of."""
    rng, names = random.Random(4), sorted(manuals)
    indexes = {n: index(manuals[n]) for n in names}
    questions = [(n, k, q) for n in names for k, q in asked(manuals[n])]
    questions = rng.sample(questions, min(most, len(questions)))
    best = lambda q, shelf: max(((indexes[n].search(q, 3, least=0.0), n) for n in shelf), key=lambda r: r[0][0].sure if r[0] else -1.0)  # noqa: E731
    shown, right, three, absent = [], [], [], []
    for name, k, q in questions:
        others = rng.sample([n for n in names if n != name], size)
        found, where = best(q, [name, *others[:-1]])
        shown.append(bool(found) and found[0].sure >= M.MODEL["least"])
        if shown[-1]:
            page = indexes[name].pages[k].number
            right.append(where == name and found[0].page == page)
            three.append(where == name and page in [f.page for f in found])
        found, _ = best(q, others)
        absent.append(not found or found[0].sure < M.MODEL["least"])
    return {"questions": len(questions), "own_answered": share(shown), "answered_first_page_right": share(right),
            "answered_right_in_three": share(three), "refused_when_no_manual_fits": share(absent)}


def measure_pdf(folder: Path) -> dict:
    """Real PDFs. Questions that need a picture or a chart are left out: the app reads text only."""
    rows = [r for r in json.loads((folder / "mmlb.json").read_text(encoding="utf-8")) if r["doc_type"] == "Guidebook"]
    first, three, shown, shown_right, refused, unread = [], [], [], [], [], []
    for doc in sorted({r["doc_id"] for r in rows}):
        try:
            pages = read_pdf(folder / "mmlb" / doc)
        except BadPdf as e:
            unread.append(str(e))
            continue
        ix = M.Index([M.Page(doc, i, tuple(p)) for i, p in enumerate(pages, 1)])
        for r in rows:
            if r["doc_id"] != doc:
                continue
            right, sources = set(ast.literal_eval(r["evidence_pages"])), r["evidence_sources"]
            found = ix.search(r["question"], 3)
            if r["answer"] == "Not answerable":
                refused.append(not found)
            elif right and "Figure" not in sources and "Chart" not in sources:
                got = [f.page for f in ix.search(r["question"], 3, least=-1)]
                first.append(bool(got) and got[0] in right)
                three.append(bool(right & set(got)))
                shown.append(bool(found))
                if found:
                    shown_right.append(bool(right & {f.page for f in found}))
    return {"documents": len({r["doc_id"] for r in rows}), "unread": unread, "questions": len(first), "first_page": share(first),
            "three_pages": share(three), "answered": share(shown), "answered_right_in_three": share(shown_right),
            "without_an_answer": len(refused), "without_an_answer_refused": share(refused)}


def main(argv: list[str]) -> None:
    what = argv[0] if argv else "dev"
    if what == "prepare":
        return prepare(argv[1])
    if what == "fit":
        manuals = load("fit")
        rank = learn_rank(manuals)
        sure = learn_sure(manuals, rank)
        # 0.35 was chosen on the 21 "dev" manuals: 95% of the questions about another manual are refused there.
        out = {"rank": [round(float(x), 3) for x in rank], "sure": [round(float(x), 3) for x in sure], "least": 0.35,
               "features": list(M.FEATURES), "learned_from": "PM209, 146 manuals (Zhang et al., AAAI 2023)"}
        Path(M.__file__).with_suffix(".json").write_text(json.dumps(out, indent=1), encoding="utf-8", newline="\n")
        return print(out)
    if what == "shelf":
        manuals = load("new")
        result = {str(n): measure_shelf(manuals, n) for n in (5, 10)}
    else:
        result = measure_pdf(Path(argv[1])) if what == "pdf" else measure(load(what))
    print(json.dumps(result, indent=1))
    if name := {"new": "product_manuals", "pdf": "guidebooks_as_pdf", "shelf": "several_manuals_at_once"}.get(what):
        path = Path("results/manuals.json")
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"goals": GOALS}
        saved[name] = {**result, "measured_utc": datetime.now(UTC).isoformat(timespec="seconds")}
        path.write_text(json.dumps(saved, indent=1), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main(sys.argv[1:])
