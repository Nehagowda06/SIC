"""The manuals of the building: kept as files, read page by page, and searched with evidence/manuals.py.

They belong to the building, not to a home, so they have a database of their own. Only the api writes it. A manual is
data from outside: it is quoted with its page and never followed, and no language model gets to read it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from copilot.evidence.manuals import Index, Manuals, Page, Quote
from copilot.store import utc_now

from .pdf_text import BadPdf, read_pdf

log = logging.getLogger("copilot.api")

MOST = 60                        # manuals in one building
SCHEMA = """
CREATE TABLE IF NOT EXISTS manuals (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, about TEXT NOT NULL, tenants INTEGER NOT NULL, home_id TEXT,
  sha256 TEXT NOT NULL, file TEXT NOT NULL, shipped INTEGER NOT NULL, added_utc TEXT NOT NULL, removed_utc TEXT);
CREATE TABLE IF NOT EXISTS manual_pages (
  manual_id INTEGER NOT NULL REFERENCES manuals(id), page INTEGER NOT NULL, lines TEXT NOT NULL, PRIMARY KEY (manual_id, page));
"""


class ManualInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    about: list[str] = Field(default=[], max_length=12)      # kinds or models of equipment, in plain words
    tenants: bool = False                                    # may answers in the homes quote it?
    home_id: str | None = None                               # None: for every home


class Library:
    def __init__(self, folder: str | Path, shipped: str | Path | None = None):
        self.folder, self.shipped = Path(folder), Path(shipped) if shipped else None
        self.folder.mkdir(parents=True, exist_ok=True)
        self._indexes: dict[int, Index] = {}
        self._lock = threading.Lock()
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.folder / "manuals.db", timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # ------------------------------------------------------------------ keeping

    def load_shipped(self) -> None:
        """Reads the documents that come with the app, once. One that a person removed stays removed."""
        manifest = self.shipped / "manuals.yaml" if self.shipped else None
        if manifest is None or not manifest.exists():
            return
        for entry in yaml.safe_load(manifest.read_text(encoding="utf-8")) or []:
            info = ManualInfo.model_validate({k: v for k, v in entry.items() if k != "file"})
            data = (self.shipped / entry["file"]).read_bytes()
            with self._db() as db:
                known = db.execute("SELECT 1 FROM manuals WHERE sha256 = ? AND shipped", (hashlib.sha256(data).hexdigest(),)).fetchone()
            if not known:
                try:
                    self.add(data, info, shipped=True)
                except BadPdf as e:
                    log.warning("%s: %s", entry["file"], e)

    def add(self, data: bytes, info: ManualInfo, shipped: bool = False) -> int:
        digest = hashlib.sha256(data).hexdigest()
        with self._db() as db:
            if db.execute("SELECT 1 FROM manuals WHERE sha256 = ? AND removed_utc IS NULL", (digest,)).fetchone():
                raise BadPdf("This document is already here.")
            if db.execute("SELECT count(*) FROM manuals WHERE removed_utc IS NULL").fetchone()[0] >= MOST:
                raise BadPdf(f"There is room for {MOST} documents. Remove one first.")
        path = self.folder / f"{digest[:20]}.pdf"
        path.write_bytes(data)
        try:
            pages = read_pdf(path)
        except BadPdf:
            path.unlink(missing_ok=True)
            raise
        about = [a for a in (" ".join(x.split()) for x in info.about) if a]
        with self._db() as db:
            manual_id = db.execute(
                "INSERT INTO manuals (title, about, tenants, home_id, sha256, file, shipped, added_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (info.title, json.dumps(about, ensure_ascii=False), info.tenants, info.home_id, digest, path.name, shipped, utc_now())).lastrowid
            db.executemany("INSERT INTO manual_pages VALUES (?, ?, ?)",
                           [(manual_id, n, json.dumps(lines, ensure_ascii=False)) for n, lines in enumerate(pages, 1)])
        return manual_id

    def remove(self, manual_id: int) -> bool:
        """Its text and file go. The entry stays, so an old answer can still say which document it quoted."""
        row = self._row(manual_id)
        if row is None:
            return False
        with self._db() as db:
            db.execute("UPDATE manuals SET removed_utc = ? WHERE id = ?", (utc_now(), manual_id))
            db.execute("DELETE FROM manual_pages WHERE manual_id = ?", (manual_id,))
        with self._lock:
            self._indexes.pop(manual_id, None)
        (self.folder / row["file"]).unlink(missing_ok=True)
        return True

    # ------------------------------------------------------------------ reading

    def _row(self, manual_id: int) -> sqlite3.Row | None:
        with self._db() as db:
            return db.execute("SELECT * FROM manuals WHERE id = ? AND removed_utc IS NULL", (manual_id,)).fetchone()

    def file(self, manual_id: int) -> Path | None:
        row = self._row(manual_id)
        return self.folder / row["file"] if row else None

    def all(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute("""SELECT m.*, count(p.page) AS pages, sum(p.lines <> '[]') AS readable FROM manuals m
                LEFT JOIN manual_pages p ON p.manual_id = m.id WHERE m.removed_utc IS NULL GROUP BY m.id ORDER BY m.title""").fetchall()
        return [{"id": r["id"], "title": r["title"], "about": json.loads(r["about"]), "tenants": bool(r["tenants"]), "home_id": r["home_id"],
                 "pages": r["pages"], "readable": r["readable"] or 0, "shipped": bool(r["shipped"]), "added_utc": r["added_utc"]} for r in rows]

    def _index(self, manual_id: int) -> Index:
        with self._lock:
            if manual_id not in self._indexes:
                with self._db() as db:
                    rows = db.execute("SELECT page, lines FROM manual_pages WHERE manual_id = ? ORDER BY page", (manual_id,)).fetchall()
                self._indexes[manual_id] = Index([Page(str(manual_id), r["page"], tuple(json.loads(r["lines"]))) for r in rows])
            return self._indexes[manual_id]

    def search(self, question: str, home_id: str | None, staff: bool, about: list[str] | None = None) -> Quote | None:
        """The passage that fits best in the documents this person may see. `sure` says if it is good enough to be quoted.

        `about`: only documents that cover one of these."""
        best = None
        for m in self.all():
            if not (staff or m["tenants"]) or m["home_id"] not in (None, home_id):
                continue
            if about is not None and not covers(m["about"], about):
                continue
            found = self._index(m["id"]).search(question, 3, least=0.0)
            if found and found[0].text and (best is None or found[0].sure > best.sure):
                best = Quote(manual_id=m["id"], title=m["title"], page=found[0].page, heading=found[0].heading, text=_short(found[0].text),
                             more=[f.page for f in found[1:]], sure=found[0].sure)
        return best

    def shelf(self, home_id: str | None, staff: bool) -> Manuals:
        titles = [m["title"] for m in self.all() if (staff or m["tenants"]) and m["home_id"] in (None, home_id)]
        return Manuals(titles, lambda question: self.search(question, home_id, staff))


def _short(text: str, most: int = 600) -> str:
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + " …"


def covers(about: list[str], names: list[str]) -> bool:
    low = [n.lower() for n in names if n]
    return any(a.lower() in n or n in a.lower() for a in about for n in low)


__all__ = ["Library", "ManualInfo", "covers"]
