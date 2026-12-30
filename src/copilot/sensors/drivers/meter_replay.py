"""Plays an electricity meter from recorded hourly use, at the pace of the clock.

options: {path: config/recordings/meter.csv, note: What the screens say about the recording}

Columns: hour, kwh. Hour 0 is a Monday, 0:00, and the file holds whole weeks. The last week is played again and again, so that
Monday morning in the recording is Monday morning here. The weeks before it are the past of the meter (recorded_use).
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
from functools import lru_cache

from copilot.contracts import DeviceConfig, Origin, RawReading

from ..base import BaseDriver

WEEK = 168
START = datetime(2024, 1, 1)       # a Monday. The counter stood at 0 then


@lru_cache(maxsize=8)
def load(path: str) -> tuple[float, ...]:
    with open(path, encoding="utf-8", newline="") as f:
        use = tuple(float(r["kwh"]) for r in csv.DictReader(f))
    if not use or len(use) % WEEK:
        raise ValueError(f"{path} must hold whole weeks")
    return use


def recorded_use(path: str, hour: datetime, now: datetime) -> float | None:
    """What the recording says about an hour before now, in local time. None for a time before the recording."""
    use = load(path)
    monday = lambda t: t.date() - timedelta(days=t.weekday())  # noqa: E731
    back = (monday(now) - monday(hour)).days // 7
    first = len(use) - WEEK * (back + 1)
    return use[first + hour.weekday() * 24 + hour.hour] if back >= 0 and first >= 0 else None


def counter(path: str, now: datetime) -> float:
    week = load(path)[-WEEK:]
    hours, rest = divmod((now - START).total_seconds() / 3600, 1)
    weeks, hour = divmod(int(hours), WEEK)
    return weeks * sum(week) + sum(week[:hour]) + week[hour] * rest


class Driver(BaseDriver):
    origin = Origin.REPLAY

    def __init__(self, config: DeviceConfig, now=datetime.now):
        super().__init__(config)
        if len(config.channels) != 1:
            raise ValueError(f"{config.device_id}: meter_replay has exactly one channel")
        self._path, self._now = config.options["path"], now

    def open(self) -> None:
        load(self._path)

    def read(self) -> list[RawReading]:
        value = counter(self._path, self._now())
        return [RawReading(channel_id=self.config.channels[0].channel_id, value=round(value, 3), raw=value)]
