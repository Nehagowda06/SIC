"""Electricity meters: hourly use from the counter, the next 24 hours, and whether something stays on. It only reads.

A home's own meter shows when people sleep or are away. So only the home's own screen gets its numbers, and staff see no more
than whether it answers. A meter that is `shared`, for the whole building, is for the engineer.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import median

from copilot.contracts import Inventory, MeterConfig, Origin, Quality
from copilot.quality import energy
from copilot.sensors.drivers.meter_replay import recorded_use
from copilot.store import ApiStore

from .service import EdgeNotReady, Service

HOUR = timedelta(hours=1)
KEEP_DAYS = 60                     # how far back is looked
CATCH_UP = 48                      # hours that are worked out after a break
NEAR_S = 300                       # the counter must have been read this close to the full hour
KIND = "power_stays_on"
PRIVATE = "Only the screen in this home shows the electricity it uses."


def _now(service: Service) -> datetime:
    return datetime.fromisoformat(service.clock.utc()).astimezone()


def _key(hour: datetime) -> str:
    return hour.astimezone(timezone.utc).isoformat(timespec="minutes")


def _hour(t: datetime) -> datetime:
    return t.replace(minute=0, second=0, microsecond=0)


def _back(t: datetime, hours: int) -> datetime:
    """Real hours, also over the night when the clocks change."""
    return (t.astimezone(timezone.utc) - hours * HOUR).astimezone()


def update(service: Service, s: ApiStore, inv: Inventory) -> None:
    """Writes the finished hours that are not stored yet. An hour without a reading at both ends stays unknown."""
    if not inv.meters or not service.clock.synced():
        return
    now = _now(service)
    this = _hour(now)
    for m in inv.meters:
        newest = s.recent(m.channel_id, service.clock.boot_id, 1)
        if not newest:
            continue
        moved_in = None if m.shared else s.tenancy_started()
        origin, have, rows = newest[0].origin, s.meter_hours(m.channel_id, _key(_back(this, 24 * KEEP_DAYS))), []
        path = inv.device_of(m.channel_id).options.get("path") if origin is Origin.REPLAY else None

        def at(t: datetime, m=m):
            ns = service.clock.mono_ns() - int((now - t).total_seconds() * 1e9)
            o = s.reading_at(m.channel_id, service.clock.boot_id, ns)
            return o if o and o.quality is not Quality.INVALID and ns - o.mono_ns <= NEAR_S * 1e9 else None

        for n in range(1, (24 * KEEP_DAYS if path else CATCH_UP) + 1):
            hour = _back(this, n)
            if moved_in and _key(hour) < moved_in:         # nothing is kept about the tenant before
                break
            if _key(hour) in have:
                continue
            a, b = (at(hour), at(_back(this, n - 1))) if n <= CATCH_UP else (None, None)
            kwh = b.value - a.value if a and b else None
            if kwh is None and path:                   # a recording knows its own past
                kwh = recorded_use(path, hour.replace(tzinfo=None), now.replace(tzinfo=None))
            if kwh is not None and 0 <= kwh <= m.max_kw:       # below 0 the counter was changed, far above it jumped
                rows.append((m.channel_id, _key(hour), round(kwh, 4), origin.value))
        if rows:
            s.add_meter_hours(rows)


class Use:
    """What one meter counted, hour by hour, up to the last full hour. A new tenant's begins when they moved in."""

    def __init__(self, service: Service, s: ApiStore, m: MeterConfig):
        self.meter, self.now = m, _now(service)
        self.this = _hour(self.now)
        since = max(filter(None, (_key(_back(self.this, 24 * KEEP_DAYS)), None if m.shared else s.tenancy_started())))
        self.hours = s.meter_hours(m.channel_id, since)

    def day(self, back: int) -> list[float | None]:
        """The 24 hours of a calendar day. 0 is today."""
        midnight = self.this.replace(hour=0) - timedelta(days=back)
        return [self.hours.get(_key((midnight.replace(tzinfo=None) + h * HOUR).astimezone())) for h in range(24)]

    def forecast(self) -> energy.Forecast | None:
        past = [self.hours.get(_key(_back(self.this, n))) for n in range(energy.BACK, 0, -1)]
        return energy.forecast(past, self.this.weekday() * 24 + self.this.hour, "building" if self.meter.shared else "home")

    def extra(self) -> energy.StaysOn | None:
        return energy.still_on([energy.always_on([float("nan") if v is None else v for v in self.day(n)]) for n in range(KEEP_DAYS - 1, 0, -1)])


def extra_view(x: energy.StaysOn | None) -> dict | None:
    return {"extra_w": round(x.extra_kw * 1000, -1), "usual_w": round(x.usual_kw * 1000, -1), "days": x.days,
            "kwh_a_day": round(24 * x.extra_kw, 1)} if x else None


def overview(service: Service, *, staff: bool) -> list[dict]:
    with service.open() as s:
        e = service.edge(s)
        if not e.inventory.meters:
            return []
        update(service, s, e.inventory)
        now = {c.channel.channel_id: c for c in service._channels(s, e)}
        out = []
        for m in e.inventory.meters:
            c = now[m.channel_id]
            row = {"id": m.meter_id, "label": m.label, "shared": m.shared, "origin": c.origin.value if c.origin else None,
                   "recording": e.inventory.device_of(m.channel_id).options.get("note"),
                   "answers": e.running and c.current is not None}
            if staff and not m.shared:
                out.append(row | {"private": PRIVATE})
                continue
            u = Use(service, s, m)
            f, days = u.forecast(), [u.day(n) for n in range(7, -1, -1)]
            known = [v for v in days[-1] if v is not None]
            out.append(row | {
                "today_kwh": round(sum(known), 1) if known else None, "today_hours": len(known), "now_hour": u.this.hour,
                "days": [{"date": (u.this - timedelta(days=7 - n)).date().isoformat(), "known": sum(v is not None for v in d),
                          "kwh": round(sum(v for v in d if v is not None), 1) if any(v is not None for v in d) else None} for n, d in enumerate(days[:-1])],
                "last_24": [None if (v := u.hours.get(_key(_back(u.this, n)))) is None else round(v, 3) for n in range(24, 0, -1)],
                "forecast": None if f is None else {"kwh": round(f.total, 1), "low": round(f.low, 1), "high": round(f.high, 1),
                                                    "hours": [round(v, 3) for v in f.hours],
                                                    "most_at": (u.this + max(range(24), key=f.hours.__getitem__) * HOUR).hour},
                "known_days": round(len(u.hours) / 24, 1), "needs_days": 14,
                "extra": extra_view(u.extra())})
        return out


def stay_on(service: Service, s: ApiStore, inv: Inventory) -> list[tuple[MeterConfig, dict]]:
    """For the list of faults: shared meters on which something new never goes off."""
    if not any(m.shared for m in inv.meters):
        return []
    update(service, s, inv)
    return [(m, x) for m in inv.meters if m.shared and (x := extra_view(Use(service, s, m).extra()))]


def watched_a_day(service: Service, s: ApiStore, inv: Inventory, meter_id: str, since_utc: str) -> bool:
    """After a repair: one whole day of the calendar, midnight to midnight, is known. Before that nothing can be said."""
    m = next((m for m in inv.meters if m.meter_id == meter_id), None)
    if m is None:
        return False
    u, since = Use(service, s, m), datetime.fromisoformat(since_utc)
    days = max(0, (u.now - since.astimezone()).days + 1)
    return any(u.this.replace(hour=0) - timedelta(days=n) >= since and None not in u.day(n) for n in range(1, min(days, KEEP_DAYS) + 1))


def story(use: Use) -> dict | None:
    """How the extra use began, for the investigation."""
    x = use.extra()
    if x is None or x.days + energy.USUAL + 1 > KEEP_DAYS:
        return None
    least = [energy.always_on([float("nan") if v is None else v for v in use.day(n)]) for n in (x.days, x.days + 1)]
    total = lambda days: [sum(d) for n in days if None not in (d := use.day(n))]  # noqa: E731
    now, before = total(range(1, x.days + 1)), total(range(x.days + 1, x.days + 1 + energy.USUAL))
    return {"extra": extra_view(x), "at_once": least[0] - least[1] >= 0.7 * x.extra_kw, "began": use.this.date() - timedelta(days=x.days),
            "rest_kwh": None if not now or not before else median(now) - median(before) - 24 * x.extra_kw}


def keep(service: Service) -> None:
    """Called now and then, so that no hour is lost while nobody looks."""
    try:
        with service.open() as s:
            update(service, s, service.edge(s).inventory)
    except EdgeNotReady:
        pass


__all__ = ["KIND", "PRIVATE", "keep", "overview", "stay_on", "watched_a_day"]
