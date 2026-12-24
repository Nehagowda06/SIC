"""Base recordings, and the faults we add to them by software.

A trace keeps the clean values beside the corrupted ones, so the scorer always
knows what the room was really like and which readings were damaged.
"""

from __future__ import annotations

import csv
import random
from dataclasses import dataclass, field, replace
from pathlib import Path

from copilot.contracts import Inventory
from copilot.sensors.sim import Driver as SimDriver

FAULTS = ("dropped", "aged", "spike", "stuck", "offset")
GAP_S = 90             # how long a dropped or aged channel has been silent when the question is asked
SPIKE = {"air_temperature": 12.0, "relative_humidity": 30.0}
OFFSET = {"air_temperature": 3.0, "relative_humidity": 12.0}

Row = tuple[float, float | None]


@dataclass
class Trace:
    session: str
    origin: str                              # live or sim
    clean: dict[str, list[Row]]
    rows: dict[str, list[Row]]               # what the system gets to see
    damaged: dict[str, dict[int, str]] = field(default_factory=dict)     # channel -> row index -> fault
    fault: str | None = None

    @property
    def end_s(self) -> float:
        return max(r[-1][0] for r in self.clean.values() if r)


def simulated(inv: Inventory, seed: int, minutes: float = 25) -> Trace:
    """A made-up session. It checks the tools and is never a result (DESIGN.md, rules 8 and 11)."""
    rng = random.Random(seed)
    clean: dict[str, list[Row]] = {}
    for d in inv.devices:
        options = {**d.options, "seed": seed * 100 + len(clean), "signals": {
            cid: {**s, "base": s["base"] + (0 if d.channels[0].hazard else rng.uniform(-3, 4)),
                  "swing": s["swing"] * (1 if d.channels[0].hazard else rng.uniform(1, 5))}
            for cid, s in d.options["signals"].items()}}
        t = 0.0
        driver = SimDriver(d.model_copy(update={"options": options}), now=lambda: t, sleep=lambda s: None)
        while t <= minutes * 60:
            for r in driver.read():
                clean.setdefault(r.channel_id, []).append((t, r.value))
            t += d.interval_s
    return Trace(f"sim-{seed}", "sim", clean, dict(clean))


def recorded(path: str | Path) -> Trace:
    """A session from the real kit, saved with `python -m copilot.dev export`."""
    clean: dict[str, list[Row]] = {}
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            clean.setdefault(row["channel_id"], []).append(
                (float(row["t_s"]), float(row["value"]) if row["value"] else None))
    return Trace(Path(path).stem, "live", clean, dict(clean))


def corrupt(trace: Trace, fault: str, inv: Inventory, seed: int = 0) -> Trace:
    """Damage every climate channel near the end, just before the question is asked."""
    rng, rows, damaged = random.Random(f"{trace.session}{fault}{seed}"), dict(trace.clean), {}
    for cid, clean in trace.clean.items():
        quantity = inv.channel(cid).measurand
        if quantity not in SPIKE:
            continue
        end, out, hit = trace.end_s, list(clean), {}
        if fault == "dropped":
            hit = {i: (t, None) for i, (t, _) in enumerate(clean) if t > end - GAP_S}
        elif fault == "aged":
            out = [r for r in clean if r[0] <= end - GAP_S]
        elif fault == "spike":
            usable = [i for i, (t, v) in enumerate(clean) if v is not None and t > 60]
            for i in {usable[-1], *rng.sample(usable[:-5], 4)}:
                hit[i] = (clean[i][0], clean[i][1] + SPIKE[quantity])
        elif fault == "stuck":
            held = next(v for t, v in clean if t > end - 600 and v is not None)
            hit = {i: (t, held) for i, (t, v) in enumerate(clean) if t > end - 600}
        elif fault == "offset":
            hit = {i: (t, None if v is None else v + OFFSET[quantity] * (t - end + 900) / 900)
                   for i, (t, v) in enumerate(clean) if t > end - 900}
        else:
            raise ValueError(f"unknown fault {fault!r}")
        for i, row in hit.items():
            out[i] = row
        rows[cid], damaged[cid] = out, {i: fault for i in hit}
    return replace(trace, rows=rows, damaged=damaged, fault=fault)
