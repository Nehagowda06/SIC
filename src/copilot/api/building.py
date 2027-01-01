"""All the homes behind one dashboard, and which screen may show which home."""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .access import TooManyTries, Tries
from .archive import Archive
from .cameras import Cameras
from .sounds import Sounds
from .library import Library
from .plans import Plans
from .voice import Ears
from .service import EdgeNotReady, Service

CODE_S = 600                     # how long a pairing code works
ALERTS_S = 0.2             # how often to look for a new alert. That is cheap, and it must not wait for the summary
BUDGET_S = 0.1             # how long one look may spend on homes without news
SUMMARY_S = 1.0
BOARD_SILENT_S = 15.0


class RealAlert(RuntimeError):
    """The real gas sensor of this home is reacting, so the home stays on Live."""


@dataclass
class Board:
    """A simulated board in a web page (boards.py), with its own database."""

    service: Service
    link: str | None = None
    heard: float = float("-inf")         # when it last sent something


@dataclass
class Home:
    """One home. It can have several sides that never mix: simulated sensors, virtual boards, and real sensors, each with
    its own database. The manager chooses which side every screen of this home shows."""

    home_id: str
    label: str
    floor: str | None
    base: Service                        # the simulated side, or the only one. Screens and the choice are kept here.
    live: Service | None = None
    boards: dict[str, Board] = field(default_factory=dict)       # "kit" and "full"
    fed: bool = False                    # the live readings come from a Raspberry Pi elsewhere
    _mode: str | None = None
    _alert: tuple[float, bool] = (float("-inf"), False)

    @property
    def mode(self) -> str:
        if len(self.modes) == 1:
            return "demo" if self.base.simulated() else "live"
        if self._mode is None:
            with self.base.open() as s:
                self._mode = s.mode() or "demo"
        return "live" if self.real_alert() else self._mode if self._mode in self.modes else "demo"

    @property
    def modes(self) -> list[str]:
        """What the manager can choose here."""
        return ["demo", *self.boards, *(["live"] if self.live else [])]

    def real_alert(self) -> bool:
        """A real alert shows on every screen of the home, also when the manager is trying things out on Demo."""
        if self.live is None:
            return False
        if time.monotonic() - self._alert[0] > SUMMARY_S:
            self._alert = (time.monotonic(), self.live.gas_alert())
        return self._alert[1]

    @property
    def service(self) -> Service:
        mode = self.mode
        return self.boards[mode].service if mode in self.boards else self.live if self.live and mode == "live" else self.base

    @property
    def sides(self) -> list[Service]:
        return [self.base, *(b.service for b in self.boards.values()), *([self.live] if self.live else [])]

    def choose(self, mode: str) -> None:
        if mode not in self.modes or len(self.modes) == 1:
            raise ValueError(f"{self.label} has no such sensors to choose.")
        if mode != "live" and self.real_alert():
            raise RealAlert(f"The real gas sensor in {self.label} is reacting, so it stays on real sensors.")
        with self.base.open() as s:
            s.set_mode(mode)
        self._mode = mode


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Building:
    def __init__(self, name: str, homes: list[Home], now: Callable[[], float] = time.monotonic,
                 pool: ThreadPoolExecutor | None = None, archive: Archive | None = None, library: Library | None = None, ears: Ears | None = None,
                 plans: Plans | None = None, cameras: Cameras | None = None, sounds: Sounds | None = None):
        self.name, self.archive, self.library, self.ears, self.plans, self.cameras = name, archive, library, ears, plans, cameras
        self.sounds = sounds
        self.homes = {h.home_id: h for h in homes}
        for h in homes:
            for side in h.sides:
                side.library, side.home_id, side.ears, side.plans, side.cameras = library, h.home_id, ears, plans, cameras
                side.sounds = sounds
        self._now, self._pool = now, pool
        self._codes: dict[str, tuple[str, float]] = {}       # code -> (home, until). In memory: they live ten minutes.
        self._tries = Tries(now)
        self._seen: dict[int, float] = {}
        self._marks: dict[str, tuple] = {}       # home -> what its alerts looked like when it was last worked out
        self._looked = float("-inf")
        self.news = 0                            # goes up with every change of an alert, in any home
        self._lock = threading.Lock()
        self._summary: dict = {}
        self._cards: dict[str, tuple[float, dict]] = {}      # home -> (when, what the dashboard shows of it)

    @property
    def sides(self) -> list[Service]:
        return [side for h in self.homes.values() for side in h.sides]

    @property
    def only_home(self) -> Home | None:
        return next(iter(self.homes.values())) if len(self.homes) == 1 else None

    def close(self) -> None:
        if self.cameras:
            self.cameras.stop()
        if self.sounds:
            self.sounds.stop()
        for h in self.homes.values():
            for side in h.sides:
                side.close()
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ screens

    def pairing_code(self, home_id: str) -> dict:
        """Six digits that connect one screen to one home, once."""
        with self._lock:
            now = self._now()
            self._codes = {c: v for c, v in self._codes.items() if v[1] > now and v[0] != home_id}
            code = next(c for c in iter(lambda: f"{secrets.randbelow(10**6):06d}", None) if c not in self._codes)
            self._codes[code] = (home_id, now + CODE_S)
            return {"code": code, "expires_s": CODE_S}

    def pair(self, code: str, label: str) -> tuple[Home, str] | None:
        """(home, cookie value), or None when the code is wrong or too old."""
        with self._lock:
            self._tries.check()
            home_id, until = self._codes.pop(code, (None, 0))
            if home_id is None or until <= self._now():
                self._tries.failed()
                return None
        home, token = self.homes[home_id], secrets.token_urlsafe(32)
        with home.base.open() as s:
            s.add_monitor(label.strip() or "Monitor", _digest(token))
        return home, f"{home_id}.{token}"

    def home_of(self, cookie: str | None) -> Home | None:
        """The one home this screen may show. With a single home there is nothing to choose, so no pairing."""
        if self.only_home:
            return self.only_home
        home_id, _, token = (cookie or "").partition(".")
        home = self.homes.get(home_id)
        if home is None or not token:
            return None
        with home.base.open() as s:
            monitor = s.monitor_by_hash(_digest(token))
            if monitor is None:
                return None
            if self._now() - self._seen.get((home_id, monitor["id"]), float("-inf")) > 60:
                self._seen[(home_id, monitor["id"])] = self._now()
                s.monitor_seen(monitor["id"])
        return home

    # -------------------------------------------------------------------- pages

    def summary(self) -> dict:
        """Every home, most urgent first. A home whose alerts changed is worked out at once. The others follow once a
        second, a few at a time, so that with many homes an alert never waits behind them."""
        with self._lock:
            now = self._now()
            if self._cards and now - self._looked < ALERTS_S:
                return self._summary
            marks = {h: self.homes[h].service.alert_mark() for h in self.homes}         # before reading, so none is missed
            alerts = [h for h in self.homes if h not in self._cards or marks[h] != self._marks.get(h)]
            stale = sorted((h for h in self.homes if h not in alerts and now - self._cards[h][0] >= SUMMARY_S), key=lambda h: self._cards[h][0])
            until = time.perf_counter() + BUDGET_S
            for n, h in enumerate(alerts + stale):
                if h not in alerts and n and time.perf_counter() > until:
                    break
                self._cards[h] = now, self._one(self.homes[h])
            self.news += marks != self._marks
            self._marks, self._looked = marks, self._now()
            self._summary = {"name": self.name, "homes": sorted((c for _, c in self._cards.values()), key=lambda c: c["attention"])}
            return self._summary

    def _one(self, h: Home) -> dict:
        return {"home_id": h.home_id, "label": h.label, "floor": h.floor, **h.service.summary(),
                "mode": h.mode, "modes": h.modes, "real_alert": h.real_alert(),
                "boards": {k: {"link": b.link, "sending": time.monotonic() - b.heard < BOARD_SILENT_S}
                           for k, b in h.boards.items()}}

    def look(self) -> int:
        """Has any alert changed? Compare with the last answer."""
        self.summary()
        return self.news

    def _each(self, read: Callable[[Service], object]):
        for h in self.homes.values():
            try:
                yield h, read(h.service)
            except EdgeNotReady:
                yield h, None

    def messages(self) -> list[dict]:
        found = [{"home_id": h.home_id, "home": h.label, **m}
                 for h, rows in self._each(Service.staff_messages) for m in rows or []]
        # Open before closed, urgent before the rest, then newest first.
        return sorted(sorted(found, key=lambda m: m["ts_utc"], reverse=True),
                      key=lambda m: (m["state"] == "done", not (m["urgent"] and m["state"] != "done")))

    def each(self, name: str, read: Callable[[Service], object]) -> list[dict]:
        """The same question to every home. None from a home that was never started."""
        return [{"home_id": h.home_id, "home": h.label, name: found} for h, found in self._each(read)]

    def monitors(self) -> list[dict]:
        out = []
        for h in self.homes.values():
            with h.base.open() as s:
                out.append({"home_id": h.home_id, "home": h.label, "floor": h.floor, "monitors": s.monitors(),
                            "tenancy_started": s.tenancy_started()})
        return out

    def choose_mode(self, mode: str, home_ids: list[str]) -> None:
        for home_id in home_ids:
            self.homes[home_id].choose(mode)
        with self._lock:
            self._cards.clear()                 # the next look shows it

    def notify(self, text: str, home_ids: list[str]) -> int:
        for home_id in home_ids:
            with self.homes[home_id].service.open() as s:
                s.add_notice(text.strip())
        return len(home_ids)


__all__ = ["Board", "Building", "Home", "RealAlert", "TooManyTries"]
