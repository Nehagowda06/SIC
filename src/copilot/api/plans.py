"""Plans of the building: models (IFC) and pictures of floor plans. Staff add one, link its rooms to ours, and put it to use.

Like the documents they belong to the building, with a database of their own that only the api writes. A plan never touches the
inventory or the edge process: it changes how rooms are drawn and what the building model says, and only after a person said so.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import yaml

from copilot.contracts.plans import BuildingPlan, PictureRooms, PlanRoom, RoomKinds
from copilot.store import utc_now

from .ifc import MAX_BYTES, BadPlan, read_ifc

MOST = 10                        # plans in one building
MAX_PICTURE = 20 * 1024 * 1024
SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('draft', 'used')), plan TEXT NOT NULL,
  picture TEXT, wide INTEGER, high INTEGER, asked TEXT, added_utc TEXT NOT NULL, used_utc TEXT);
CREATE TABLE IF NOT EXISTS plan_links (
  plan_id INTEGER NOT NULL REFERENCES plans(id), room_id TEXT NOT NULL, home_id TEXT NOT NULL, zone_id TEXT NOT NULL,
  PRIMARY KEY (plan_id, room_id), UNIQUE (plan_id, home_id, zone_id));
"""


class InUse(BadPlan):
    """The plan cannot be changed right now."""


def ready() -> bool:
    """Are the libraries that read plans installed? They are extra: pip install -e ".[plans]"."""
    return all(importlib.util.find_spec(m) for m in ("ifcopenshell", "shapely", "cv2"))


class Plans:
    def __init__(self, folder: str | Path, words: str | Path):
        self.folder, self.words = Path(folder), Path(words)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.kinds = RoomKinds.model_validate(yaml.safe_load(self.words.read_text(encoding="utf-8")))
        self._reading = threading.Lock()             # one at a time: a large model needs a lot of memory
        self._used: list[tuple[int, str, BuildingPlan, dict]] | None = None
        for left in self.folder.glob("upload-*"):    # from an upload that was cut off
            left.unlink(missing_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.folder / "plans.db", timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # ------------------------------------------------------------------ adding and changing

    def add(self, file: Path, name: str) -> int:
        """`file` is read and then deleted. What we keep is the plan, and for a picture a small copy of it."""
        try:
            if not ready():
                raise BadPlan('This computer cannot read plans yet. Install the extra part: pip install -e ".[plans]"')
            with self._db() as db:
                if db.execute("SELECT count(*) FROM plans").fetchone()[0] >= MOST:
                    raise BadPlan(f"There is room for {MOST} plans. Remove one first.")
            with file.open("rb") as f:
                head = f.read(4096)
            picture = wide = high = None
            if b"ISO-10303-21" in head:
                if not self._reading.acquire(blocking=False):
                    raise InUse("Another plan is being read. Try again when it is done.")
                try:
                    plan = read_ifc(file, self.words)
                finally:
                    self._reading.release()
            elif head.startswith((b"\x89PNG", b"\xff\xd8\xff")) or head[8:12] == b"WEBP":
                from .sketch import tidy_picture
                if file.stat().st_size > MAX_PICTURE:
                    raise BadPlan(f"The picture is larger than {MAX_PICTURE // 1024 // 1024} MB.")
                picture, wide, high = tidy_picture(file.read_bytes())
                plan = BuildingPlan(source="picture")
            else:
                raise BadPlan("Use a building model (.ifc), or a picture of a floor plan (PNG or JPEG).")
        finally:
            file.unlink(missing_ok=True)
        with self._db() as db:
            plan_id = db.execute("INSERT INTO plans (name, state, plan, wide, high, added_utc) VALUES (?, 'draft', ?, ?, ?, ?)",
                                 (name, plan.model_dump_json(), wide, high, utc_now())).lastrowid
            if picture:
                path = self.folder / f"picture-{plan_id}.png"
                path.write_bytes(picture)
                db.execute("UPDATE plans SET picture = ? WHERE id = ?", (path.name, plan_id))
        return plan_id

    def _draft(self, db: sqlite3.Connection, plan_id: int) -> sqlite3.Row:
        row = db.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
        if row is None:
            raise LookupError(plan_id)
        if row["state"] != "draft":
            raise InUse("This plan is in use. Stop using it before you change it.")
        return row

    def draw(self, plan_id: int, asked: PictureRooms) -> None:
        """Rooms in a picture, from a person's taps and boxes. Links to rooms that still have the same name stay."""
        from .sketch import draw
        with self._db() as db:
            row = self._draft(db, plan_id)
            if not row["picture"]:
                raise BadPlan("The rooms of a building model come from the file.")
        plan = draw((self.folder / row["picture"]).read_bytes(), asked, self.kinds, row["name"])
        before = {r.room_id: r.name for f in BuildingPlan.model_validate_json(row["plan"]).floors for r in f.rooms}
        now = {r.room_id: r.name for f in plan.floors for r in f.rooms}
        with self._db() as db:
            self._draft(db, plan_id)
            db.execute("UPDATE plans SET plan = ?, asked = ? WHERE id = ?", (plan.model_dump_json(), asked.model_dump_json(), plan_id))
            for room_id, name in before.items():
                if now.get(room_id) != name:
                    db.execute("DELETE FROM plan_links WHERE plan_id = ? AND room_id = ?", (plan_id, room_id))

    def link(self, plan_id: int, links: list[tuple[str, str, str]]) -> None:
        """All the links of a plan, as (room in the plan, home, room of that home)."""
        with self._db() as db:
            row = self._draft(db, plan_id)
            drawn = {r.room_id for f in BuildingPlan.model_validate_json(row["plan"]).floors for r in f.rooms if r.shape}
            if not {room for room, _, _ in links} <= drawn:
                raise BadPlan("This plan does not draw one of these rooms.")
            if len({room for room, _, _ in links}) < len(links) or len({(h, z) for _, h, z in links}) < len(links):
                raise BadPlan("Each room can be linked once.")
            db.execute("DELETE FROM plan_links WHERE plan_id = ?", (plan_id,))
            db.executemany("INSERT INTO plan_links VALUES (?, ?, ?, ?)", [(plan_id, *x) for x in links])

    def use(self, plan_id: int, on: bool) -> None:
        """A person puts a plan to use, or stops using it."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if on:
                row = self._draft(db, plan_id)
                if not any(r.shape for f in BuildingPlan.model_validate_json(row["plan"]).floors for r in f.rooms):
                    raise BadPlan("No room is drawn in this plan yet.")
                taken = db.execute("""SELECT p.name FROM plan_links a JOIN plan_links b USING (home_id, zone_id) JOIN plans p ON p.id = b.plan_id
                                      WHERE a.plan_id = ? AND b.plan_id <> a.plan_id AND p.state = 'used'""", (plan_id,)).fetchone()
                if taken:
                    raise InUse(f"One of these rooms is already drawn by the plan “{taken['name']}”. Stop using that one first.")
            changed = db.execute("UPDATE plans SET state = ?, used_utc = ? WHERE id = ?", ("used" if on else "draft", utc_now() if on else None, plan_id)).rowcount
            if not changed:
                raise LookupError(plan_id)
        self._used = None

    def remove(self, plan_id: int) -> bool:
        with self._db() as db:
            row = db.execute("SELECT picture FROM plans WHERE id = ?", (plan_id,)).fetchone()
            if row is None:
                return False
            db.execute("DELETE FROM plan_links WHERE plan_id = ?", (plan_id,))
            db.execute("DELETE FROM plans WHERE id = ?", (plan_id,))
        self._used = None
        if row["picture"]:
            (self.folder / row["picture"]).unlink(missing_ok=True)
        return True

    # ------------------------------------------------------------------ reading

    def all(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM plans ORDER BY state DESC, name, id").fetchall()
            links = dict(db.execute("SELECT plan_id, count(*) FROM plan_links GROUP BY plan_id").fetchall())
        out = []
        for r in rows:
            plan = BuildingPlan.model_validate_json(r["plan"])
            out.append({"id": r["id"], "name": r["name"], "state": r["state"], "source": plan.source, "made_with": plan.made_with, "added_utc": r["added_utc"],
                        "floors": sum(bool(f.rooms) for f in plan.floors), "rooms": sum(len(f.rooms) for f in plan.floors), "things": sum(len(f.things) for f in plan.floors),
                        "links": links.get(r["id"], 0)})
        return out

    def one(self, plan_id: int) -> dict | None:
        with self._db() as db:
            r = db.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
            links = db.execute("SELECT room_id, home_id, zone_id FROM plan_links WHERE plan_id = ?", (plan_id,)).fetchall()
        if r is None:
            return None
        return {"id": plan_id, "name": r["name"], "state": r["state"], "plan": json.loads(r["plan"]), "links": [dict(x) for x in links],
                "picture": {"wide": r["wide"], "high": r["high"]} if r["picture"] else None, "asked": json.loads(r["asked"]) if r["asked"] else None}

    def picture(self, plan_id: int) -> Path | None:
        with self._db() as db:
            r = db.execute("SELECT picture FROM plans WHERE id = ?", (plan_id,)).fetchone()
        return self.folder / r["picture"] if r and r["picture"] else None

    def used(self) -> list[tuple[int, str, BuildingPlan, dict[str, tuple[str, str]]]]:
        """The plans in use, as (number, name, plan, room in the plan -> (home, room of that home))."""
        if (found := self._used) is None:
            with self._db() as db:
                found = [(r["id"], r["name"], BuildingPlan.model_validate_json(r["plan"]),
                          {x["room_id"]: (x["home_id"], x["zone_id"]) for x in db.execute("SELECT * FROM plan_links WHERE plan_id = ?", (r["id"],))})
                         for r in db.execute("SELECT * FROM plans WHERE state = 'used' ORDER BY id").fetchall()]
            self._used = found
        return found

    def shapes(self, home_id: str | None) -> dict[str, dict]:
        """How to draw the rooms of one home, from the floor that shows most of them. Nothing about other homes is in it."""
        best: list[tuple[PlanRoom, str, list]] = []
        for _, _, plan, links in self.used():
            for floor in plan.floors:
                here = [(r, links[r.room_id][1], floor.openings) for r in floor.rooms if links.get(r.room_id, ("",))[0] == home_id and r.shape]
                best = max(best, here, key=len)
        if not best:
            return {}
        main = {zone: max(r.shape, key=lambda part: abs(_area(part[0]))) for r, zone, _ in best}
        x0, y0 = (min(p[i] for part in main.values() for p in part[0]) for i in (0, 1))
        out = {}
        for r, zone, openings in best:
            rings = [[(round(x - x0, 3), round(y - y0, 3)) for x, y in ring] for ring in main[zone]]
            xs, ys = zip(*rings[0])
            x, y = min(xs), min(ys)
            lines = [{"kind": o.kind, "line": [round(v - (x0, y0)[i % 2], 2) for i, v in enumerate(o.line)]} for o in openings]
            out[zone] = {"x": x, "y": y, "width": round(max(xs) - x, 3), "depth": round(max(ys) - y, 3), "kind": r.kind, "openings": [], "outline": rings,
                         "lines": [o for o in lines if _near(o["line"], x, y, max(xs), max(ys))]}
        return out


def _area(ring) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, [*ring[1:], ring[0]])) / 2


def _near(line, x0: float, y0: float, x1: float, y1: float, wall: float = 0.6) -> bool:
    x, y = (line[0] + line[2]) / 2, (line[1] + line[3]) / 2
    return x0 - wall <= x <= x1 + wall and y0 - wall <= y <= y1 + wall


__all__ = ["MAX_BYTES", "BadPlan", "InUse", "Plans", "ready"]
