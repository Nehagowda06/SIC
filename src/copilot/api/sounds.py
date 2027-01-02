"""Microphones beside machines in shared rooms: does this fan sound different than usual? It is no alarm, and it is not in the safety path.

One thread for each microphone that staff have turned on. It opens the microphone for ten seconds, now and then, turns what it
heard into 64 levels and throws the sound away. Nothing said near it is stored or understood. Only the levels are kept
(quality/sound.py). The first 200 recordings of the running machine say what is usual, and then the newest 24 together are
compared with them. What it finds is a fault for staff to look at, never evidence for an answer.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import wave
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import yaml

from copilot.contracts.sound import Hearing, MicrophoneConfig, SoundChange, SoundRule
from copilot.quality import sound as ear
from copilot.store import utc_now

from .service import EdgeNotReady, NotNow

if TYPE_CHECKING:
    from .service import Service

log = logging.getLogger(__name__)

CHANGED, DEAF = "sounds_different", "microphone_deaf"            # kinds of fault, in config/faults.yaml
HEARING_WORDS = {"fine": "It hears its machine.", "nothing": "It hears nothing at all, not even noise.", "gone": "No recording arrives.",
                 "too_loud": "It is so loud that the microphone cannot follow."}
WHERE_WORDS = {"low": "low", "middle": "middle", "high": "high"}
RATE = 48000                     # every sound card has it
AGAIN_S = 60                     # after a microphone that did not answer
ROOM = 3                         # so many times `known` recordings are kept while it learns a machine that often stands still
MOVED_DB = 3                     # below this no group of tones is named
SCHEMA = """
CREATE TABLE IF NOT EXISTS microphones (home_id TEXT, microphone_id TEXT, on_ INTEGER NOT NULL, changed_utc TEXT NOT NULL, PRIMARY KEY (home_id, microphone_id));
CREATE TABLE IF NOT EXISTS sketches (id INTEGER PRIMARY KEY, home_id TEXT NOT NULL, microphone_id TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('known', 'new')),
    heard_utc TEXT NOT NULL, levels BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS changes (id INTEGER PRIMARY KEY, home_id TEXT NOT NULL, microphone_id TEXT NOT NULL, began_utc TEXT NOT NULL, ended_utc TEXT,
    state TEXT NOT NULL CHECK (state IN ('open', 'gone', 'normal')), found TEXT NOT NULL);
"""


# ------------------------------------------------------------------ where sound comes from

class Microphone:
    """Opened for one recording, and closed again."""

    def __init__(self, config: MicrophoneConfig):
        import sounddevice
        self._sd, self.number = sounddevice, int(config.source.removeprefix("mic:"))

    def listen(self, seconds: float, stop: threading.Event) -> tuple[np.ndarray, int]:
        parts = []
        try:
            with self._sd.InputStream(samplerate=RATE, channels=1, dtype="float32", device=self.number) as stream:
                for _ in range(round(seconds)):
                    if stop.is_set():
                        break
                    parts.append(stream.read(RATE)[0][:, 0].copy())
        except (self._sd.PortAudioError, ValueError) as e:
            raise ConnectionError(f"microphone {self.number}: {e}") from None
        return (np.concatenate(parts) if parts else np.zeros(0)), RATE


class Recording:
    """Plays a folder by its list play.yaml, in a circle: a few seconds from a random place of one of the files."""

    def __init__(self, config: MicrophoneConfig):
        folder = Path(config.source.removeprefix("recording:"))
        if not (folder / "play.yaml").is_file():
            raise ConnectionError(f"no recording at {folder}")
        self._steps = []
        for step in yaml.safe_load((folder / "play.yaml").read_text(encoding="utf-8")):
            self._steps.append(([_wave(folder / f) for f in step["sounds"]], int(step["times"])))
        self._n, self._rng = 0, np.random.default_rng()

    def listen(self, seconds: float, stop: threading.Event) -> tuple[np.ndarray, int]:
        at = self._n % sum(times for _, times in self._steps)
        self._n += 1
        for sounds, times in self._steps:
            if at < times:
                break
            at -= times
        x, rate = sounds[self._rng.integers(len(sounds))]
        take = min(len(x), round(seconds / 2 * rate))
        start = int(self._rng.integers(len(x) - take + 1))
        return x[start:start + take], rate


def _wave(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path)) as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{path}: must be 16 bit")
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels())[:, 0]
        return x.astype(np.float32) / 32768, w.getframerate()


def open_source(config: MicrophoneConfig) -> Microphone | Recording:
    return Recording(config) if config.recorded else Microphone(config)


def can_listen() -> bool:
    try:
        import sounddevice  # noqa: F401
    except (ImportError, OSError):       # OSError: the PortAudio library is missing
        return False
    return True


# ------------------------------------------------------------------ one microphone

class Listener:
    def __init__(self, home_id: str, config: MicrophoneConfig, keeper: Sounds, source: Callable = open_source):
        self.home_id, self.config, self.keeper, self._source = home_id, config, keeper, source
        self.known, self.newest = (keeper.sketches(home_id, config.microphone_id, kind) for kind in ("known", "new"))
        self.runs_above: float | None = None         # dB. Only for a machine that starts and stops
        self.usual: ear.Usual | None = None
        self.open_id: int | None = keeper.still_open(home_id, config.microphone_id)
        self.hearing: Hearing | None = None
        self.hearing_count, self.hearing_since = 0, utc_now()
        self.stands_since: str | None = None
        self.now: SoundChange | None = None
        self.looked_utc: str | None = None           # when the newest recordings were last compared
        self._stop, self._lock = threading.Event(), threading.RLock()
        self._thread = threading.Thread(target=self._run, name=f"microphone-{config.microphone_id}", daemon=True)
        self._learn()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)

    @property
    def deaf(self) -> bool:
        return self.hearing not in (None, "fine") and self.hearing_count >= self.keeper.rule.deaf_lasts

    @property
    def learned(self) -> int:
        """Recordings of the running machine that it knows."""
        with self._lock:
            return len(self._running(self.known))

    def _running(self, sketches: list[np.ndarray]) -> list[np.ndarray]:
        return [s for s in sketches if self.runs_above is None or ear.level(s) >= self.runs_above]

    def _learn(self) -> None:
        rule = self.keeper.rule
        if self.usual is not None or not self.known:
            return
        self.runs_above = ear.runs_above(np.stack(self.known), rule) if len(self.known) >= rule.known // 4 else None
        if len(running := self._running(self.known)) >= rule.known:
            self.usual = ear.learn(np.stack(running[-rule.known:]), rule)

    def _run(self) -> None:
        source = None
        while not self._stop.is_set():
            wait = self.config.every_s
            try:
                source = source or self._source(self.config)
                x, rate = source.listen(self.keeper.rule.listen_s, self._stop)
                if self._stop.is_set():
                    return
                heard = ear.hearing(x)
                self.take(heard, ear.sketch(x, rate) if heard == "fine" else None)
                del x
            except (OSError, ValueError, ImportError) as e:
                log.warning("microphone %s: %s", self.config.microphone_id, e)
                source, wait = None, min(wait, AGAIN_S)
                self.take("gone")
            except Exception:
                log.exception("microphone %s", self.config.microphone_id)
                source, wait = None, min(wait, AGAIN_S)
                self.take("gone")
            self._stop.wait(wait)

    def take(self, heard: Hearing, sketch: np.ndarray | None = None) -> None:
        with self._lock:
            rule, now = self.keeper.rule, utc_now()
            if heard != self.hearing:
                self.hearing, self.hearing_count, self.hearing_since = heard, 0, now
            self.hearing_count += 1
            if sketch is None:
                return
            if self.usual is None:
                self.known.append(sketch)
                self.known = self.known[-ROOM * rule.known:]
                self.keeper.add(self, "known", sketch, ROOM * rule.known)
                self._learn()
                return
            if self.runs_above is not None and ear.level(sketch) < self.runs_above:
                self.stands_since = self.stands_since or now       # nothing to compare. That it stands may be as it should be
                return
            self.stands_since = None
            self.newest = (self.newest + [sketch])[-rule.together:]
            self.keeper.add(self, "new", sketch, rule.together)
            if len(self.newest) < rule.together:
                return
            self.now, self.looked_utc = ear.compare(np.stack(self.newest), self.usual, rule), now
            if self.now.times > 1 and self.open_id is None:
                self.open_id = self.keeper.open_change(self, self.now)
            elif self.open_id is not None and self.now.times <= 1 / rule.over:       # clearly back, not only at the edge
                self._close("gone")
            elif self.open_id is not None:
                self.keeper.update_change(self.open_id, self.now)

    def _close(self, state: str) -> None:
        if self.open_id is not None:
            self.keeper.close_change(self.open_id, state)
        self.open_id = None

    def normal_now(self) -> None:
        """Staff looked at the machine and say: it may sound like this. Learning starts with the newest recordings."""
        with self._lock:
            if self.open_id is None:
                raise NotNow("Nothing sounds different now.")
            keep = self.newest
            self.start_again()
            for s in keep:
                self.known.append(s)
                self.keeper.add(self, "known", s, ROOM * self.keeper.rule.known)

    def start_again(self) -> None:
        """Another machine, or the microphone hangs elsewhere."""
        with self._lock:
            self._close("normal")
            self.keeper.forget(self.home_id, self.config.microphone_id)
            self.known, self.newest, self.usual, self.runs_above, self.now, self.looked_utc, self.stands_since = [], [], None, None, None, None, None


# ------------------------------------------------------------------ all microphones

class Sounds:
    def __init__(self, folder: str | Path, rule: SoundRule, source: Callable = open_source):
        self.folder, self.rule, self._source = Path(folder), rule, source
        self.folder.mkdir(parents=True, exist_ok=True)
        self.listeners: dict[tuple[str, str], Listener] = {}
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.folder / "sounds.db", timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def is_on(self, home_id: str, microphone_id: str) -> bool:
        with self._db() as db:
            row = db.execute("SELECT on_ FROM microphones WHERE home_id = ? AND microphone_id = ?", (home_id, microphone_id)).fetchone()
        return bool(row and row["on_"])

    def turn(self, home_id: str, config: MicrophoneConfig, on: bool) -> None:
        if on and not config.recorded and not can_listen():
            raise NotNow('This computer cannot listen yet: pip install -e ".[sounds]"')
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO microphones VALUES (?, ?, ?, ?)", (home_id, config.microphone_id, int(on), utc_now()))
        key = home_id, config.microphone_id
        self.follow({key: config}, only=key)

    def follow(self, wanted: dict[tuple[str, str], MicrophoneConfig], only: tuple[str, str] | None = None) -> None:
        """Starts the microphones that are on, and stops the others and those that left the inventory."""
        for key in [k for k in self.listeners if only in (None, k)]:
            if key not in wanted or wanted[key] != self.listeners[key].config or not self.is_on(*key):
                self.listeners.pop(key).stop()
        for key, config in wanted.items():
            if key not in self.listeners and self.is_on(*key):
                listener = self.listeners[key] = Listener(key[0], config, self, self._source)
                listener.start()

    def keep(self, homes: dict[str, Service]) -> None:
        self.follow({(home_id, m.microphone_id): m for home_id, service in homes.items() for m in microphones_of(service)})

    def stop(self) -> None:
        for x in self.listeners.values():
            x.stop()
        self.listeners.clear()

    # ---------------------------------------------------------- levels

    def sketches(self, home_id: str, microphone_id: str, kind: str) -> list[np.ndarray]:
        with self._db() as db:
            rows = db.execute("SELECT levels FROM sketches WHERE home_id = ? AND microphone_id = ? AND kind = ? ORDER BY id", (home_id, microphone_id, kind)).fetchall()
        return [np.frombuffer(r["levels"], "<f4") for r in rows]

    def add(self, x: Listener, kind: str, sketch: np.ndarray, most: int) -> None:
        mine = (x.home_id, x.config.microphone_id, kind)
        with self._db() as db:
            db.execute("INSERT INTO sketches (home_id, microphone_id, kind, heard_utc, levels) VALUES (?, ?, ?, ?, ?)", (*mine, utc_now(), sketch.astype("<f4").tobytes()))
            db.execute("DELETE FROM sketches WHERE home_id = ? AND microphone_id = ? AND kind = ? AND id NOT IN "
                       "(SELECT id FROM sketches WHERE home_id = ? AND microphone_id = ? AND kind = ? ORDER BY id DESC LIMIT ?)", (*mine, *mine, most))

    def forget(self, home_id: str, microphone_id: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM sketches WHERE home_id = ? AND microphone_id = ?", (home_id, microphone_id))

    # ---------------------------------------------------------- changes

    def still_open(self, home_id: str, microphone_id: str) -> int | None:
        rows = self.changes(home_id, microphone_id, "open")
        return rows[0]["id"] if rows else None

    def open_change(self, x: Listener, found: SoundChange) -> int:
        with self._db() as db:
            return db.execute("INSERT INTO changes (home_id, microphone_id, began_utc, state, found) VALUES (?, ?, ?, 'open', ?)",
                              (x.home_id, x.config.microphone_id, utc_now(), found.model_dump_json())).lastrowid

    def update_change(self, change_id: int, found: SoundChange) -> None:
        with self._db() as db:
            db.execute("UPDATE changes SET found = ? WHERE id = ? AND state = 'open'", (found.model_dump_json(), change_id))

    def close_change(self, change_id: int, state: str) -> None:
        with self._db() as db:
            db.execute("UPDATE changes SET state = ?, ended_utc = ? WHERE id = ? AND state = 'open'", (state, utc_now(), change_id))

    def changes(self, home_id: str, microphone_id: str, state: str | None = None, most: int = 12) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM changes WHERE home_id = ? AND microphone_id = ? AND (? IS NULL OR state = ?) ORDER BY id DESC LIMIT ?",
                              (home_id, microphone_id, state, state, most)).fetchall()
        return [{**dict(r), "found": SoundChange.model_validate_json(r["found"])} for r in rows]


def words(c: SoundChange, rule: SoundRule) -> str:
    """What is different, as measured. Never what is wrong with the machine."""
    parts = []
    if c.louder_db <= -rule.stopped:
        parts.append("It is so much quieter that it may stand still.")
    elif abs(c.louder_db) >= rule.louder:
        parts.append(f"It is {abs(c.louder_db):.0f} dB {'louder' if c.louder_db > 0 else 'quieter'} than usual.")
    if abs(c.where_db) >= MOVED_DB and c.louder_db > -rule.stopped:
        parts.append(f"The {WHERE_WORDS[c.where]} tones got {'stronger' if c.where_db > 0 else 'weaker'} most.")
    if c.tone_hz:
        parts.append(f"A tone near {float(f'{c.tone_hz:.2g}'):.0f} Hz stands out more than before.")
    return " ".join(parts) or "The mix of its tones is different than usual."


def microphones_of(service: Service) -> list[MicrophoneConfig]:
    try:
        with service.open() as s:
            return service.edge(s).inventory.microphones
    except EdgeNotReady:
        return []


def found(sounds: Sounds | None, home_id: str, configs: list[MicrophoneConfig]) -> list[tuple[str, MicrophoneConfig, str, str]]:
    """For the list of faults: (kind, microphone, since, detail)."""
    out = []
    for c in configs if sounds else ():
        x = sounds.listeners.get((home_id, c.microphone_id))
        if x is None:
            continue
        if x.deaf:
            out.append((DEAF, c, x.hearing_since, HEARING_WORDS[x.hearing]))
        elif here := sounds.changes(home_id, c.microphone_id, "open"):
            out.append((CHANGED, c, here[0]["began_utc"], words(here[0]["found"], sounds.rule)))
    return out


def looked_since(sounds: Sounds | None, home_id: str, microphone_id: str, since_utc: str) -> bool:
    """After a repair: were all of the newest recordings made since then, with the machine running?"""
    if sounds is None or (home_id, microphone_id) not in sounds.listeners:
        return False
    with sounds._db() as db:
        n = db.execute("SELECT COUNT(*) FROM sketches WHERE home_id = ? AND microphone_id = ? AND kind = 'new' AND heard_utc > ?", (home_id, microphone_id, since_utc)).fetchone()[0]
    return n >= sounds.rule.together


def another(sounds: Sounds | None, home_id: str, microphone_id: str, since_utc: str) -> bool:
    """Did the change that is there now begin after this time?"""
    here = sounds.changes(home_id, microphone_id, "open") if sounds else []
    return bool(here) and here[0]["began_utc"] > since_utc


def _all(building) -> Iterator[tuple]:
    for home in building.homes.values():
        try:
            with home.service.open() as s:
                inv = home.service.edge(s).inventory
        except EdgeNotReady:
            continue
        for m in inv.microphones:
            yield home, m, inv.zones[m.zone_id].label


def notice(building, sounds: Sounds | None) -> list[dict]:
    """For every tenant: which microphones there are, and if they are on. Nobody has to ask."""
    return [{"where": where, "machine": m.label, "on": bool(sounds and (home.home_id, m.microphone_id) in sounds.listeners), "recording": m.recorded}
            for home, m, where in _all(building)]


def page(building, sounds: Sounds) -> dict:
    rows, rule = [], sounds.rule
    for home, m, where in _all(building):
        x = sounds.listeners.get((home.home_id, m.microphone_id))
        row = {"home_id": home.home_id, "home": home.label, "microphone_id": m.microphone_id, "label": m.label, "where": where, "note": m.note,
               "recording": m.recorded, "every_s": m.every_s, "on": x is not None, "can_listen": m.recorded or can_listen(),
               "changes": [{k: c[k] for k in ("id", "began_utc", "ended_utc", "state")} | {"words": words(c["found"], rule)} for c in sounds.changes(home.home_id, m.microphone_id)]}
        if x is not None:
            with x._lock:
                row |= {"hearing": x.hearing, "deaf": x.deaf, "hearing_words": HEARING_WORDS.get(x.hearing), "learned": min(rule.known, x.learned), "ready": x.usual is not None,
                        "newest": len(x.newest), "stands_since": x.stands_since, "looked_utc": x.looked_utc, "times": x.now.times if x.now else None}
                if x.usual is not None:
                    row["tones"] = {"hz": [round(float(v)) for v in ear.CENTRES], "low": _round(x.usual.low), "high": _round(x.usual.high),
                                    "now": _round(np.mean(x.newest, axis=0)) if len(x.newest) == rule.together else None}
        rows.append(row)
    return {"microphones": rows, "known": rule.known, "together": rule.together, "listen_s": rule.listen_s}


def _round(v: np.ndarray) -> list[float]:
    return [round(float(x), 1) for x in v]


__all__ = ["CHANGED", "DEAF", "Sounds", "another", "found", "looked_since", "microphones_of", "notice", "page", "words"]
