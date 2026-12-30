"""Keeps the history of the rooms in a Postgres database, so "Look back" survives a restart and can go back a week.

Off unless COPILOT_HISTORY_URL is set. Any Postgres will do. It holds one average for each room, quantity and minute:
no questions, messages, photos or names. The raw readings stay in the home's own database, and nothing here is evidence
for an answer. If this database is slow or away, the rest of the app does not wait for it.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone

log = logging.getLogger("copilot.api")

KEEP = timedelta(days=7)
MINUTE = 60
CATCH_UP_S = 5 * MINUTE              # a short break in the connection leaves no gap
AGAIN_S = 30.0                       # after a failure, screens do not wait for another one

TABLE = """CREATE TABLE IF NOT EXISTS room_history (
    side text NOT NULL,              -- a home and where its readings come from: flat-101, flat-101.live, flat-101.kit
    origin text NOT NULL,            -- live, sim or replay. Never mixed.
    zone_id text NOT NULL,
    quantity text NOT NULL,
    at timestamptz NOT NULL,         -- the minute
    value real NOT NULL,
    PRIMARY KEY (side, origin, zone_id, quantity, at))"""


class Unavailable(RuntimeError):
    """The history database did not answer."""


class Archive:
    def __init__(self, url: str, now=lambda: datetime.now(timezone.utc)):
        self._url, self._now = url, now
        self._db, self._down_until = None, float("-inf")
        self._lock = threading.RLock()
        self._stop = threading.Event()

    # ----------------------------------------------------------- connection

    def _run(self, work):
        """Do `work` with a cursor. An old connection may have died, so that is tried once more with a new one."""
        import psycopg

        with self._lock:
            if time.monotonic() < self._down_until:
                raise Unavailable
            for fresh in (False, True):
                try:
                    if self._db is None or fresh:
                        self._close()
                        # Prepared statements do not work through every connection pooler.
                        self._db = psycopg.connect(self._url, connect_timeout=5, prepare_threshold=None, autocommit=True)
                        self._db.execute("SET statement_timeout = 5000")
                        self._db.execute(TABLE)
                    with self._db.transaction(), self._db.cursor() as cur:
                        return work(cur)
                except psycopg.Error as e:
                    problem = type(e).__name__           # the text of the error can hold the address
            self._close()
            self._down_until = time.monotonic() + AGAIN_S
            log.warning("the history database did not answer (%s)", problem)
            raise Unavailable

    @property
    def answering(self) -> bool:
        """Whether the last try worked."""
        return self._db is not None and time.monotonic() >= self._down_until

    def _close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    # ----------------------------------------------------------- writing

    def save(self, services) -> int:
        """The last minutes of every room. A minute that is already there stays as it is."""
        with self._lock:                 # so forget() never runs between reading and writing
            rows, now = [], self._now()
            for s in services:
                if (h := s.recent_history(CATCH_UP_S, MINUTE)) is None:
                    continue
                for zone_id, quantities in h["rooms"].items():
                    for quantity, line in quantities.items():
                        for ago, value in enumerate(reversed(line)):
                            if value is not None:
                                at = (now - timedelta(seconds=(ago + .5) * MINUTE)).replace(second=0, microsecond=0)
                                rows.append((s.side, h["origin"], zone_id, quantity, at, value))
            if rows:
                self._run(lambda cur: cur.executemany(
                    "INSERT INTO room_history (side, origin, zone_id, quantity, at, value) VALUES (%s, %s, %s, %s, %s, %s)"
                    " ON CONFLICT DO NOTHING", rows))
            return len(rows)

    def tidy(self) -> None:
        self._run(lambda cur: cur.execute("DELETE FROM room_history WHERE at < %s", (self._now() - KEEP,)))

    def forget(self, home_id: str) -> None:
        """All sides of one home, for a new tenant."""
        self._down_until = float("-inf")
        self._run(lambda cur: cur.execute(
            "DELETE FROM room_history WHERE side = %s OR starts_with(side, %s)", (home_id, home_id + ".")))

    # ----------------------------------------------------------- reading

    def read(self, side: str, origin: str, window_s: int, step_s: int) -> dict[tuple[str, str], dict[int, float]]:
        """(room, quantity) -> steps back from now -> average."""
        now, out = self._now(), {}
        def work(cur):
            cur.execute(
                "SELECT zone_id, quantity, floor(extract(epoch FROM %s - at) / %s)::int AS step, avg(value) FROM room_history"
                " WHERE side = %s AND origin = %s AND at > %s AND at <= %s GROUP BY zone_id, quantity, step",
                (now, step_s, side, origin, now - timedelta(seconds=window_s), now))
            return cur.fetchall()
        for zone_id, quantity, step, value in self._run(work):
            out.setdefault((zone_id, quantity), {})[step] = value
        return out

    # ----------------------------------------------------------- running

    def start(self, services) -> None:
        threading.Thread(target=self._keep, args=(services,), name="history", daemon=True).start()

    def _keep(self, services) -> None:
        rounds = 0
        while not self._stop.wait(MINUTE):
            try:
                self.save(services)
                if rounds % 60 == 0:
                    self.tidy()
                rounds += 1
            except Unavailable:
                pass                     # logged already
            except Exception:
                log.exception("saving the history")

    def stop(self) -> None:
        self._stop.set()
