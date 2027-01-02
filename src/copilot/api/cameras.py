"""Watches the shared places of the building with a camera: did something change there, and can the camera still see?

- It is off until staff turn it on, and only for cameras that the inventory marks as shared. There is none inside a home.
- Single pictures live in memory for a minute and are never stored. What is stored is a still picture without passers-by, and only
  when nobody seems to be in it: the normal view, and the two small pictures of a change, which are deleted after some days.
- It says that somebody is there and then waits. It never says who, how many or what they do.
- It is no alarm: not for gas, smoke, fire or burglars. It only reads, and nothing is switched because of it.
"""

from __future__ import annotations

import base64
import ipaddress
import logging
import os
import re
import sqlite3
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import yaml

from copilot.contracts.camera import CameraConfig, CameraRules, Sight, Spot, ViewRule
from copilot.quality import view as look
from copilot.store import utc_now

from .eyes import Eyes
from .service import EdgeNotReady, Service

log = logging.getLogger("copilot.api")

CHANGED, BLIND = "view_changed", "camera_blind"
MAX_SIDE = 1024
ANSWER_S = 8
AGAIN_S = 30                     # after a camera did not answer
SIGHT_WORDS: dict[Sight, str] = {
    "covered": "The picture is one plain surface, as when something covers the lens.",
    "blurred": "The picture is much less sharp than it was.",
    "other_view": "It shows something else than before, as when the camera was turned or moved.",
    "frozen": "It keeps sending exactly the same picture.",
    "silent": "No picture arrives."}
SCHEMA = """
CREATE TABLE IF NOT EXISTS cameras (
  home_id TEXT NOT NULL, camera_id TEXT NOT NULL, on_ INTEGER NOT NULL, since_utc TEXT NOT NULL, PRIMARY KEY (home_id, camera_id));
CREATE TABLE IF NOT EXISTS views (
  id INTEGER PRIMARY KEY, home_id TEXT NOT NULL, camera_id TEXT NOT NULL, file TEXT NOT NULL, sharpness REAL NOT NULL,
  by_ TEXT NOT NULL CHECK (by_ IN ('app', 'staff')), added_utc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS changes (
  id INTEGER PRIMARY KEY, home_id TEXT NOT NULL, camera_id TEXT NOT NULL, spot TEXT NOT NULL, began_utc TEXT NOT NULL, ended_utc TEXT,
  state TEXT NOT NULL CHECK (state IN ('open', 'gone', 'normal')), before TEXT, after TEXT, thing TEXT, way TEXT);
"""


class NotNow(RuntimeError):
    """This cannot be done at the moment, and the text says why."""


# ------------------------------------------------------------------- sources

def _login(camera_id: str) -> str | None:
    """user:password from .env, so it never stands in the inventory: COPILOT_CAMERA_LOGIN_CORRIDOR for the camera `corridor`."""
    return os.environ.get(f"COPILOT_CAMERA_LOGIN_{camera_id.upper().replace('-', '_')}") or None


def inside(source: str) -> str:
    """The address of the camera, which must be a number inside the building's network."""
    host = re.match(r"\w+://(\[?[^/:\]]+)", source)
    try:
        ip = ipaddress.ip_address(host.group(1) if host else "")
    except ValueError:
        raise ValueError(f"{source}: write the address of the camera as numbers, such as 192.168.1.70") from None
    if ip.version != 4 or not ip.is_private or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        raise ValueError(f"{source}: this address is not inside a building")
    return str(ip)


class Stream:
    """A camera on a cable of this machine, or one that sends a stream (RTSP). Only ever read."""

    def __init__(self, config: CameraConfig):
        import cv2
        login = _login(config.camera_id)
        if config.source.startswith("usb:"):
            self._film = cv2.VideoCapture(int(config.source[4:]))
        else:
            inside(config.source)
            address = config.source.replace("://", f"://{login}@", 1) if login else config.source
            self._film = cv2.VideoCapture(address, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 1000 * ANSWER_S, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 1000 * ANSWER_S])
        if not self._film.isOpened():
            raise ConnectionError("the camera does not answer")

    def picture(self, wait_s: float, stop: threading.Event) -> np.ndarray:
        """Takes what arrives in the meantime out of the way, so the picture is of now and not of a minute ago."""
        until = time.monotonic() + wait_s
        while time.monotonic() < until and not stop.is_set():
            if not self._film.grab():
                raise ConnectionError("the camera stopped sending")
        ok, picture = self._film.read()
        if not ok:
            raise ConnectionError("the camera stopped sending")
        return picture

    def close(self) -> None:
        self._film.release()


class _NoDetour(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_more):         # an answer must not send us out of the building
        return None


class Snapshot:
    """A camera that gives one picture for each request (http://.../snapshot.jpg)."""

    def __init__(self, config: CameraConfig):
        inside(config.source)
        login = _login(config.camera_id)
        head = {"Authorization": "Basic " + base64.b64encode(login.encode()).decode()} if login else {}
        self._ask = urllib.request.Request(config.source, headers=head)
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoDetour)

    def picture(self, wait_s: float, stop: threading.Event) -> np.ndarray:
        import cv2
        stop.wait(wait_s)
        try:
            with self._open.open(self._ask, timeout=ANSWER_S) as r:
                data = r.read(20_000_000)
        except OSError:
            raise ConnectionError("the camera does not answer") from None
        picture = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if picture is None:
            raise ConnectionError("the camera sent something that is not a picture")
        return picture

    def close(self) -> None:
        pass


class Recording:
    """Plays still pictures in a circle, as play.yaml in their folder says. A little noise is added, as a living camera has."""

    def __init__(self, config: CameraConfig, root: Path = Path(".")):
        import cv2
        folder = root / config.source.removeprefix("recording:")
        self._parts = [(float(p["for_s"]), cv2.imread(str(folder / p["picture"]))) for p in yaml.safe_load((folder / "play.yaml").read_text(encoding="utf-8"))]
        self._began, self._noise = time.monotonic(), np.random.default_rng(1)

    def picture(self, wait_s: float, stop: threading.Event) -> np.ndarray:
        stop.wait(wait_s)
        at = (time.monotonic() - self._began) % sum(s for s, _ in self._parts)
        for seconds, picture in self._parts:
            if at < seconds:
                break
            at -= seconds
        return np.clip(picture + self._noise.normal(0, 1.5, picture.shape), 0, 255).astype(np.uint8)

    def close(self) -> None:
        pass


def open_source(config: CameraConfig) -> Stream | Snapshot | Recording:
    return Recording(config) if config.recorded else Snapshot(config) if config.source.startswith("http://") else Stream(config)


# ------------------------------------------------------------------ one camera

def smaller(picture: np.ndarray) -> np.ndarray:
    import cv2
    r = MAX_SIDE / max(picture.shape[:2])
    return cv2.resize(picture, None, fx=r, fy=r, interpolation=cv2.INTER_AREA) if r < 1 else picture


def cut(picture: np.ndarray, spot: Spot, side: int = 336) -> np.ndarray:
    """The changed place with some room around it, as a square. The rest of the picture is not kept."""
    import cv2
    high, wide = picture.shape[:2]
    size = int(min(1.6 * max(spot.width * wide, spot.height * high), high, wide))
    x = int(min(max((spot.x + spot.width / 2) * wide - size / 2, 0), wide - size))
    y = int(min(max((spot.y + spot.height / 2) * high - size / 2, 0), high - size))
    return cv2.resize(picture[y:y + size, x:x + size], (side, side), interpolation=cv2.INTER_AREA)


@dataclass
class Known:
    """A picture of the normal view."""

    picture: np.ndarray
    values: np.ndarray
    sharpness: float


@dataclass
class Round:
    """What one still picture showed."""

    sight: Sight
    somebody: bool = False               # or something moves all the time, which may be somebody
    spots: list[Spot] = field(default_factory=list)
    picture: np.ndarray | None = None    # only when nobody seems to be in it
    values: np.ndarray | None = None
    calm: bool = False                   # nothing comes near to a change, so this may be learned as another light


def judge(frames: list[np.ndarray], known: list[Known], eyes: Eyes, rule: ViewRule) -> Round:
    """One still picture against the normal view. Everything that a camera sees goes through here, in the app and in eval/camera.py."""
    if look.frozen(frames):
        return Round("frozen")
    picture = look.still(frames)
    sharp = float(np.median([k.sharpness for k in known])) if known else None
    if (seen := look.sight(picture, sharp, None, rule)) != "fine":
        return Round(seen)
    values = eyes.values(picture)
    diff = look.difference(values, [k.values for k in known]) if known else None
    if (seen := look.sight(picture, sharp, diff, rule)) != "fine":
        return Round(seen)
    # Any of the two is enough: the network misses people who lie down or are far away, and those move. No picture is given back then.
    if look.restless(frames, picture, rule).any() or eyes.people(picture, rule.person):
        return Round("fine", somebody=True)
    if diff is None:
        return Round("fine", picture=picture, values=values)
    return Round("fine", spots=look.spots(diff, rule), picture=picture, values=values, calm=bool((diff - np.median(diff)).max() < 0.75 * rule.apart))


@dataclass
class Tracked:
    spot: Spot
    seen: int = 1                        # still pictures in a row
    missed: int = 0
    change_id: int | None = None


class Watch:
    """One camera: takes pictures, judges them, and remembers what lasts."""

    def __init__(self, home_id: str, config: CameraConfig, keeper: Cameras, source: Callable = open_source):
        self.home_id, self.config, self.keeper, self._source = home_id, config, keeper, source
        self.known, self.tracked = keeper.known(home_id, config.camera_id), keeper.still_open(home_id, config.camera_id)
        self.sight: Sight | None = None
        self.sight_count, self.sight_since = 0, utc_now()
        self.somebody_since: str | None = None
        self.newest: Round | None = None             # the last one that nobody was in
        self.looked_utc: str | None = None           # when a still picture was last compared
        self._stop, self._lock = threading.Event(), threading.RLock()
        self._thread = threading.Thread(target=self._run, name=f"camera-{config.camera_id}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=ANSWER_S + 2)

    @property
    def blind(self) -> bool:
        """It has not seen its place for some pictures. In the dark it waits: a cellar without light is no fault."""
        return self.sight not in (None, "fine", "dark") and self.sight_count >= self.keeper.rules.view.blind_lasts

    def _run(self) -> None:
        while not self._stop.is_set():
            source = None
            try:
                source = self._source(self.config)
                while not self._stop.is_set():
                    frames = [smaller(source.picture(self.config.seconds, self._stop)) for _ in range(self.keeper.rules.view.frames) if not self._stop.is_set()]
                    if not self._stop.is_set():
                        self.take(judge(frames, self.known, self.keeper.eyes, self.keeper.rules.view))
                    del frames
            except (OSError, ValueError) as e:
                log.warning("camera %s: %s", self.config.camera_id, e)
                self.take(Round("silent"))
            except Exception:
                log.exception("camera %s", self.config.camera_id)
                self.take(Round("silent"))
            finally:
                if source is not None:
                    source.close()
            self._stop.wait(AGAIN_S)

    def take(self, r: Round) -> None:
        with self._lock:
            rule, now = self.keeper.rules.view, utc_now()
            if r.sight != self.sight:
                self.sight, self.sight_count, self.sight_since = r.sight, 0, now
            self.sight_count += 1
            self.somebody_since = (self.somebody_since or now) if r.somebody else None
            if r.sight != "fine" or r.somebody:
                return
            self.newest, self.looked_utc = r, now
            if not self.known:
                self._learn(r, "app")
                return
            for t in self.tracked:
                hit = next((s for s in r.spots if look.same_place(s, t.spot)), None)
                t.seen, t.missed = (t.seen + 1, 0) if hit else (t.seen, t.missed + 1)
            for t in [t for t in self.tracked if t.missed >= (rule.lasts if t.change_id else 1)]:
                self.tracked.remove(t)
                if t.change_id:
                    self.keeper.close_change(t.change_id, "gone")
            self.tracked += [Tracked(s) for s in r.spots if not any(look.same_place(s, t.spot) for t in self.tracked)]
            for t in self.tracked:
                if t.change_id is None and t.seen >= rule.lasts:
                    # The known picture that looks most like now is the fairest one to compare with.
                    best = min(self.known, key=lambda k: float(np.median(look.difference(r.values, [k.values]))))
                    t.change_id = self.keeper.open_change(self, t.spot, cut(best.picture, t.spot), cut(r.picture, t.spot))
            if r.calm and not self.tracked and len(self.known) < rule.known and float(np.median(look.difference(r.values, [k.values for k in self.known]))) > NEW_LIGHT:
                self._learn(r, "app")

    def _learn(self, r: Round, by: str) -> None:
        self.known.append(self.keeper.add_known(self.home_id, self.config.camera_id, r, by))

    def normal_now(self) -> None:
        """Staff looked at the place and say: this is how it should be."""
        with self._lock:
            if self.newest is None or self.sight != "fine" or self.somebody_since:
                raise NotNow("There is no clear picture without people yet. Try again in a few minutes.")
            for t in self.tracked:
                if t.change_id:
                    self.keeper.close_change(t.change_id, "normal")
            self.tracked = []
            # The old pictures show it as it is not any more. With them, the thing would look normal both there and gone.
            self.keeper.forget_known(self.home_id, self.config.camera_id)
            self.known = []
            self._learn(self.newest, "staff")

    def start_again(self) -> None:
        """The camera hangs elsewhere now, or the first picture was no good."""
        with self._lock:
            for t in self.tracked:
                if t.change_id:
                    self.keeper.close_change(t.change_id, "normal")
            self.keeper.forget_known(self.home_id, self.config.camera_id)
            self.known, self.tracked, self.newest, self.sight, self.sight_count = [], [], None, None, 0


NEW_LIGHT = 0.12                 # the whole picture differs this much from every known one: worth keeping as another light


# ----------------------------------------------------------------- all cameras

class Cameras:
    def __init__(self, folder: str | Path, rules: CameraRules, eyes: Eyes | None, source: Callable = open_source):
        self.folder, self.rules, self.eyes, self._source = Path(folder), rules, eyes, source
        self.folder.mkdir(parents=True, exist_ok=True)
        self.watches: dict[tuple[str, str], Watch] = {}
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.folder / "cameras.db", timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # -------------------------------------------------------- on and off

    def is_on(self, home_id: str, camera_id: str) -> bool:
        with self._db() as db:
            row = db.execute("SELECT on_ FROM cameras WHERE home_id = ? AND camera_id = ?", (home_id, camera_id)).fetchone()
        return bool(row and row["on_"])

    def turn(self, home_id: str, config: CameraConfig, on: bool) -> None:
        if on and self.eyes is None:
            raise NotNow('This computer cannot look at pictures yet: pip install -e ".[cameras]", then python -m copilot.api.eyes get')
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO cameras VALUES (?, ?, ?, ?)", (home_id, config.camera_id, int(on), utc_now()))
        self.follow({(home_id, config.camera_id): config}, only=(home_id, config.camera_id))

    def follow(self, wanted: dict[tuple[str, str], CameraConfig], only: tuple[str, str] | None = None) -> None:
        """Starts the cameras that are on, and stops the others and those that left the inventory."""
        for key in [k for k in self.watches if only in (None, k)]:
            if key not in wanted or wanted[key] != self.watches[key].config or not self.is_on(*key):
                self.watches.pop(key).stop()
        for key, config in wanted.items():
            if self.eyes is not None and key not in self.watches and self.is_on(*key):
                watch = self.watches[key] = Watch(key[0], config, self, self._source)
                watch.start()

    def keep(self, homes: dict[str, Service]) -> None:
        """Called now and then: follows the inventories, and deletes pictures whose time is over."""
        wanted = {}
        for home_id, service in homes.items():
            for c in cameras_of(service):
                wanted[home_id, c.camera_id] = c
        self.follow(wanted)
        old = (datetime.fromisoformat(utc_now()) - timedelta(hours=self.rules.view.keep_h)).isoformat(timespec="milliseconds")
        with self._db() as db:
            for r in db.execute("SELECT id, before, after FROM changes WHERE before IS NOT NULL AND began_utc < ?", (old,)).fetchall():
                self._drop(r["before"], r["after"])
                db.execute("UPDATE changes SET before = NULL, after = NULL WHERE id = ?", (r["id"],))

    def stop(self) -> None:
        for w in self.watches.values():
            w.stop()
        self.watches.clear()

    # ---------------------------------------------------------- pictures

    def _drop(self, *files: str | None) -> None:
        for f in files:
            if f:
                (self.folder / f).unlink(missing_ok=True)

    def _write(self, name: str, picture: np.ndarray) -> str:
        import cv2
        (self.folder / name).write_bytes(cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes())
        return name

    def known(self, home_id: str, camera_id: str) -> list[Known]:
        import cv2
        out = []
        with self._db() as db:
            rows = db.execute("SELECT * FROM views WHERE home_id = ? AND camera_id = ? ORDER BY id", (home_id, camera_id)).fetchall()
        for r in rows:
            path = self.folder / r["file"]
            if path.is_file():
                picture = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                out.append(Known(picture, self.eyes.values(picture), r["sharpness"]))
        return out

    def add_known(self, home_id: str, camera_id: str, r: Round, by: str) -> Known:
        sharp = look.sharpness(r.picture)
        with self._db() as db:
            view_id = db.execute("INSERT INTO views (home_id, camera_id, file, sharpness, by_, added_utc) VALUES (?, ?, '', ?, ?, ?)",
                                 (home_id, camera_id, sharp, by, utc_now())).lastrowid
            db.execute("UPDATE views SET file = ? WHERE id = ?", (self._write(f"view-{view_id}.jpg", r.picture), view_id))
        return Known(r.picture, r.values, sharp)

    def forget_known(self, home_id: str, camera_id: str) -> None:
        with self._db() as db:
            for r in db.execute("SELECT file FROM views WHERE home_id = ? AND camera_id = ?", (home_id, camera_id)).fetchall():
                self._drop(r["file"])
            db.execute("DELETE FROM views WHERE home_id = ? AND camera_id = ?", (home_id, camera_id))

    def picture(self, home_id: str, camera_id: str, which: str, change_id: int | None = None) -> Path | None:
        with self._db() as db:
            if which == "view":
                row = db.execute("SELECT file FROM views WHERE home_id = ? AND camera_id = ? ORDER BY id DESC", (home_id, camera_id)).fetchone()
            else:
                row = db.execute(f"SELECT {'before' if which == 'before' else 'after'} AS file FROM changes WHERE id = ? AND home_id = ? AND camera_id = ?",
                                 (change_id, home_id, camera_id)).fetchone()
        path = self.folder / row["file"] if row and row["file"] else None
        return path if path and path.is_file() else None

    # ----------------------------------------------------------- changes

    def still_open(self, home_id: str, camera_id: str) -> list[Tracked]:
        with self._db() as db:
            rows = db.execute("SELECT id, spot FROM changes WHERE home_id = ? AND camera_id = ? AND state = 'open'", (home_id, camera_id)).fetchall()
        return [Tracked(Spot.model_validate_json(r["spot"]), self.rules.view.lasts, 0, r["id"]) for r in rows]

    def open_change(self, watch: Watch, spot: Spot, before: np.ndarray, after: np.ndarray) -> int:
        named = self.eyes.name(before, after, self.rules)
        with self._db() as db:
            change_id = db.execute("INSERT INTO changes (home_id, camera_id, spot, began_utc, state, thing, way) VALUES (?, ?, ?, ?, 'open', ?, ?)",
                                   (watch.home_id, watch.config.camera_id, spot.model_dump_json(), utc_now(), named and named.thing, named and named.way)).lastrowid
            db.execute("UPDATE changes SET before = ?, after = ? WHERE id = ?",
                       (self._write(f"change-{change_id}-before.jpg", before), self._write(f"change-{change_id}-after.jpg", after), change_id))
        return change_id

    def close_change(self, change_id: int, state: str) -> None:
        with self._db() as db:
            db.execute("UPDATE changes SET state = ?, ended_utc = ? WHERE id = ? AND state = 'open'", (state, utc_now(), change_id))

    def changes(self, home_id: str, camera_id: str, state: str | None = None, most: int = 12) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM changes WHERE home_id = ? AND camera_id = ? AND (? IS NULL OR state = ?) ORDER BY id DESC LIMIT ?",
                              (home_id, camera_id, state, state, most)).fetchall()
        return [dict(r) for r in rows]

    def words(self, change: dict) -> str:
        """Always our own sentence. The picture model only picks a word from the list."""
        if change["thing"] is None:
            return "Something in the view changed and stayed so."
        thing = self.rules.things[change["thing"]].label
        return f"{'Something new is there' if change['way'] == 'new' else 'Something is not there any more'}: the picture model takes it for {thing}. Seen in a picture, not measured."


def cameras_of(service: Service) -> list[CameraConfig]:
    try:
        with service.open() as s:
            return service.edge(s).inventory.cameras
    except EdgeNotReady:
        return []


def found(cameras: Cameras | None, home_id: str, configs: list[CameraConfig]) -> list[tuple[str, CameraConfig, str, str]]:
    """For the list of faults: (kind, camera, since, detail)."""
    out = []
    for c in configs if cameras else ():
        w = cameras.watches.get((home_id, c.camera_id))
        if w is None:
            continue
        if w.blind:
            out.append((BLIND, c, w.sight_since, SIGHT_WORDS[w.sight]))
        elif here := cameras.changes(home_id, c.camera_id, "open"):
            more = f" {len(here) - 1} more in the same view." if len(here) > 1 else ""
            out.append((CHANGED, c, here[-1]["began_utc"], cameras.words(here[0]) + more))
    return out


def looked_since(cameras: Cameras | None, home_id: str, camera_id: str, since_utc: str) -> bool:
    """After a repair: did it see its place again since then, with nobody in the way?"""
    w = cameras.watches.get((home_id, camera_id)) if cameras else None
    return w is not None and w.looked_utc is not None and w.looked_utc > since_utc


def another(cameras: Cameras | None, home_id: str, camera_id: str, since_utc: str) -> bool:
    """Did every change that is there now begin after this time?"""
    here = cameras.changes(home_id, camera_id, "open") if cameras else []
    return bool(here) and all(c["began_utc"] > since_utc for c in here)


def notice(building, cameras: Cameras | None) -> list[dict]:
    """For every tenant: which cameras there are, and if they are on. Nobody has to ask."""
    out = []
    for home in building.homes.values():
        try:
            with home.service.open() as s:
                inv = home.service.edge(s).inventory
        except EdgeNotReady:
            continue
        out += [{"where": inv.zones[c.zone_id].label, "on": (home.home_id, c.camera_id) in cameras.watches if cameras else False, "recording": c.recorded} for c in inv.cameras]
    return out


def page(building, cameras: Cameras) -> dict:
    rows = []
    for home in building.homes.values():
        try:
            with home.service.open() as s:
                inv = home.service.edge(s).inventory
        except EdgeNotReady:
            continue
        for c in inv.cameras:
            w = cameras.watches.get((home.home_id, c.camera_id))
            rows.append({"home_id": home.home_id, "home": home.label, "camera_id": c.camera_id, "label": c.label, "where": inv.zones[c.zone_id].label,
                         "note": c.note, "recording": c.recorded, "on": w is not None, "sight": w.sight if w else None, "blind": bool(w and w.blind),
                         "sight_words": SIGHT_WORDS.get(w.sight) if w else None, "sight_since": w.sight_since if w else None,
                         "somebody_since": w.somebody_since if w else None, "looked_utc": w.looked_utc if w else None, "known": len(w.known) if w else 0,
                         "still_s": c.seconds * cameras.rules.view.frames,
                         "changes": [{k: x[k] for k in ("id", "began_utc", "ended_utc", "state", "thing", "way")}
                                     | {"words": cameras.words(x), "pictures": x["before"] is not None} for x in cameras.changes(home.home_id, c.camera_id)]})
    return {"cameras": rows, "can_look": cameras.eyes is not None, "lasts": cameras.rules.view.lasts, "keep_h": cameras.rules.view.keep_h}


__all__ = ["BLIND", "CHANGED", "Cameras", "NotNow", "cameras_of", "found", "judge", "looked_since", "notice", "page"]
