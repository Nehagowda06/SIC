"""Play back a recorded session from CSV (see `python -m copilot.dev export`).

options: {path: data/session.csv, speed: 1.0, loop: false}

Columns: t_s, channel_id, value, raw, error. Each read returns, for every channel,
the newest recorded reading that is now due. A gap in the recording stays a gap.
"""

from __future__ import annotations

import csv
import time

from copilot.contracts import DeviceConfig, Origin, RawReading

from .base import BaseDriver


def _number(text: str) -> float | None:
    return float(text) if text not in ("", None) else None


class Driver(BaseDriver):
    origin = Origin.REPLAY

    def __init__(self, config: DeviceConfig, now=time.monotonic):
        super().__init__(config)
        self._now = now
        self._path = config.options["path"]
        self._speed = float(config.options.get("speed", 1.0))
        self._loop = bool(config.options.get("loop", False))
        self._rows: dict[str, list[tuple[float, RawReading]]] = {}
        self._next: dict[str, int] = {}
        self._length = 0.0
        self._start = 0.0

    def open(self) -> None:
        wanted = {c.channel_id for c in self.config.channels}
        self._rows = {c: [] for c in wanted}
        with open(self._path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if row["channel_id"] in wanted:
                    value = _number(row["value"])
                    reading = RawReading(
                        channel_id=row["channel_id"], value=value, raw=_number(row.get("raw", "")),
                        error=None if value is not None else (row.get("error") or "missing in recording"))
                    self._rows[row["channel_id"]].append((float(row["t_s"]), reading))
        empty = [c for c, rows in self._rows.items() if not rows]
        if empty:
            raise ValueError(f"{self._path} has no rows for {sorted(empty)}")
        self._length = max(rows[-1][0] for rows in self._rows.values())
        self._restart()

    def _restart(self) -> None:
        self._start = self._now()
        self._next = {c: 0 for c in self._rows}

    def read(self) -> list[RawReading]:
        t = (self._now() - self._start) * self._speed
        if self._loop and t > self._length:
            self._restart()
            t = 0.0
        out = []
        for cid, rows in self._rows.items():
            due = None
            while self._next[cid] < len(rows) and rows[self._next[cid]][0] <= t:
                due = rows[self._next[cid]][1]
                self._next[cid] += 1
            if due is None:
                reason = "recording ended" if self._next[cid] >= len(rows) else "no reading in the recording"
                due = RawReading(channel_id=cid, value=None, error=reason)
            out.append(due)
        return out
