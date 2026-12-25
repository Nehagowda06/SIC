"""Made-up homes, run through the real edge code, so quality flags and alerts are the real ones.

Rooms start from public recordings where those files are given (training/README.md),
and otherwise from plausible ranges. Either way this is training data, never a result.
"""

from __future__ import annotations

import csv
import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from copilot.contracts import EvidencePack, Inventory, Profile, RawReading
from copilot.edge.collector import Delivery, Edge
from copilot.edge.outputs import Outputs
from copilot.evidence import PackBuilder
from copilot.evidence.router import Route
from copilot.policy import Policy
from copilot.policy.load import check_inventory
from copilot.store import ApiStore

ROOMS = {
    "Living room": "living", "Lounge": "living", "Dining room": "living", "Bedroom": "bedroom", "Guest room": "bedroom",
    "Children's room": "bedroom", "Main bedroom": "bedroom", "Kitchen": "kitchen", "Bathroom": "bathroom",
    "Study": "office", "Office": "office", "Studio": "living", "Hall": "other", "Laundry room": "bathroom",
}
EQUIPMENT = ["window", "fan", "ac", "heater", "dehumidifier", "humidifier", "exhaust_fan"]
FAULTS = ("silent", "failed", "jumping", "stuck", "out_of_range")
STEP_S, START_S = 10, 100_000.0


@dataclass
class Public:
    """Rows from the public recordings. Empty lists mean plausible ranges are used instead."""

    rooms: list[tuple[float, float, float, float]] = field(default_factory=list)     # °C and % at the start and end of 30 min
    comfort: list[tuple[float, float, float]] = field(default_factory=list)          # °C, %, vote from -3 cold to 3 hot


def read_rooms(path: str | Path) -> list[tuple[float, float, float, float]]:
    """UCI Appliances Energy Prediction: ten-minute rows, rooms T1..T9 with RH_1..RH_9. Number 6 is outdoors."""
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows or "RH_1" not in rows[0]:
        raise ValueError(f"{path}: expected the columns T1, RH_1 and so on")
    return [(float(a[f"T{n}"]), float(a[f"RH_{n}"]), float(b[f"T{n}"]), float(b[f"RH_{n}"]))
            for a, b in zip(rows[::3], rows[3::3]) for n in (1, 2, 3, 4, 5, 7, 8, 9)]


def read_comfort(path: str | Path) -> list[tuple[float, float, float]]:
    """ASHRAE Global Thermal Comfort Database II. Its column names differ between releases."""
    names = {"t": ("ta", "Air temperature (C)", "Air temperature (°C)"), "h": ("rh", "Relative humidity (%)"),
             "v": ("thermal_sensation", "Thermal sensation")}
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        columns = {k: next((n for n in options if n in (reader.fieldnames or [])), None) for k, options in names.items()}
        if None in columns.values():
            raise ValueError(f"{path}: no column for {[names[k] for k, c in columns.items() if c is None]}")
        out = []
        for row in reader:
            try:
                t, h, v = (float(row[columns[k]]) for k in "thv")
            except (TypeError, ValueError):
                continue                # a blank in the survey
            if 10 <= t <= 40 and 5 <= h <= 95:
                out.append((t, h, v))
    return out


def _plan(rng: random.Random, public: Public) -> dict:
    """Where one room starts, where it ends, and how the person in it feels, when a survey says so."""
    feels = None
    if public.comfort and rng.random() < 0.3:
        t1, h1, vote = rng.choice(public.comfort)
        feels = "too_hot" if vote >= 2 else "too_cold" if vote <= -2 else None
        t0, h0 = t1 + rng.uniform(-1.5, 1.5), h1 + rng.uniform(-6, 6)
    elif public.rooms and rng.random() < 0.6:
        t0, h0, t1, h1 = rng.choice(public.rooms)
    else:
        t1, h1 = rng.gauss(24.5, 3.8), rng.gauss(52, 14)
        t0 = t1 - rng.choice([0, 0, 1, -1]) * rng.uniform(0.6, 4)
        h0 = h1 - rng.choice([0, 0, 1, -1]) * rng.uniform(3, 16)
    keep = lambda v, low, high: min(high, max(low, v))
    return {"t": (keep(t0, 9, 41), keep(t1, 9, 41)), "h": (keep(h0, 12, 94), keep(h1, 12, 94)), "feels": feels}


def _inventory(rng: random.Random, policy: Policy) -> Inventory:
    labels = rng.sample(list(ROOMS), rng.choice([1, 1, 2, 2, 2, 3, 4]))
    zones, devices, controls = {}, [], []

    def add(zone: str, name: str, model: str, channels: list[dict]) -> None:
        for c in channels:
            c.setdefault("may_claim", [c["measurand"]])
        devices.append({"device_id": f"{name}-{zone}", "model": model, "driver": "sim", "zone_id": zone, "interval_s": STEP_S,
                        "options": {"signals": {c["channel_id"]: {"base": 1} for c in channels}}, "channels": channels})

    for n, label in enumerate(labels):
        z = f"z{n}"
        zones[z] = {"label": label, "plan": {"x": n * 4, "y": 0, "width": 4, "depth": 4, "kind": ROOMS[label]}}
        fine = rng.random() < 0.7          # a coarse sensor shows whole degrees
        t = {"channel_id": f"{z}.t", "measurand": "air_temperature", "unit": "degC", "range": [-10, 60], "accuracy": 0.5,
             "resolution": 0.1 if fine else 1, "calibration": "factory", "stuck_after_s": 300 if fine else None}
        h = {"channel_id": f"{z}.h", "measurand": "relative_humidity", "unit": "pct", "range": [0, 100], "accuracy": 3,
             "resolution": rng.choice([0.1, 1]) if fine else 1, "calibration": "factory", "stuck_after_s": 300 if fine else None}
        add(z, "climate", "SIM-CLIMATE", [t, h] if rng.random() < 0.94 else [t])
        if n == 0 or rng.random() < 0.3:
            add(z, "gas", "SIM-GAS", [{
                "channel_id": f"{z}.g", "measurand": "gas_response_ratio", "unit": "ratio", "range": [0, 5], "resolution": 0.01,
                "hazard": True, "warmup_s": 30, "alarm": {"direction": "below", "trigger": 0.6, "clear": 0.8}}])
        if rng.random() < 0.15:
            add(z, "co2", "SIM-NDIR", [{"channel_id": f"{z}.c", "measurand": "co2", "unit": "ppm", "range": [0, 5000],
                                        "accuracy": 50, "resolution": 1, "selective": True, "calibration": "factory"}])
        if rng.random() < 0.55:
            controls.append({"control_id": f"{z}-control", "zone_id": z, "driver": "sim", "channel_id": f"{z}.t",
                             "label": rng.choice(["air conditioner", "heat pump"]), "can": ["cool", "heat"]})
    inv = Inventory.model_validate({"site_id": "training", "emergency_number": "none", "zones": zones, "devices": devices,
                                    "outputs": [{"kind": "console"}], "controls": controls})
    check_inventory(inv, policy.lexicon)
    return inv


class _Clock:
    boot_id = "training"
    now_s = START_S

    def mono_ns(self) -> int:
        return int(self.now_s * 1e9)

    def utc(self) -> str:
        return "2026-01-01T00:00:00.000+00:00"

    def synced(self) -> bool:
        return True


class Home:
    """One made-up home after up to half an hour of readings, ready to be asked about."""

    def __init__(self, seed: int, policy: Policy, folder: str | Path, public: Public):
        rng = self.rng = random.Random(seed)
        self.seed, self.policy, self.inv = seed, policy, _inventory(rng, policy)
        self.gas = rng.random() < 0.06
        self.plans = {z: _plan(rng, public) for z in self.inv.zones}
        low = rng.choice([18, 19, 20, 21, 22, 23])
        damp = rng.choice([30, 35, 40, 45])
        self.profile = Profile(temp_min_c=low, temp_max_c=low + rng.choice([3, 4, 5]), rh_min_pct=damp,
                               rh_max_pct=damp + rng.choice([15, 20, 25]),
                               equipment=[e for e in EQUIPMENT if rng.random() < 0.6])
        self.when = datetime(2026, rng.randint(1, 12), rng.randint(1, 28), rng.randint(0, 23), rng.randint(0, 59)).astimezone()
        self.clock_ok = rng.random() < 0.95
        self.clock = _Clock()
        path = Path(folder) / f"home-{seed}.db"
        self._run(str(path))
        self.store = ApiStore(str(path))
        self._set_temperatures()

    def _run(self, db: str) -> None:
        rng, end = self.rng, self.rng.choice([60, 900, 1800, 1800, 1800, 1800])
        due: dict[float, dict[str, list[RawReading]]] = defaultdict(lambda: defaultdict(list))
        for d in self.inv.devices:
            fault = rng.choice(FAULTS) if rng.random() < 0.12 else None
            for ch in d.channels:
                bend = rng.choice([0.6, 1, 1.6])
                for n in range(end // STEP_S + 1):
                    t = n * STEP_S
                    v = self._value(ch.measurand, d.zone_id, (t / end) ** bend, end - t)
                    late = t > end - 60
                    if fault == "silent" and t > end - 200:
                        continue
                    if fault == "failed" and late:
                        v = None
                    elif fault == "jumping" and late:
                        v += ch.resolution * 100
                    elif fault == "stuck" and t > end - 700:
                        v = self._value(ch.measurand, d.zone_id, 0.7, 700, noise=False)
                    elif fault == "out_of_range" and late:
                        v = ch.range[1] * 1.5
                    if v is not None:
                        v = round(round(v / ch.resolution) * ch.resolution, 3)
                    due[t][d.device_id].append(RawReading(channel_id=ch.channel_id, value=v, raw=v,
                                                          error=None if v is not None else "no answer"))
        edge = Edge(self.inv, self.policy, db, clock=self.clock, outputs=Outputs([]))
        edge.store.db.execute("PRAGMA synchronous=OFF")
        for t in sorted(due):
            self.clock.now_s = START_S + t
            for device_id, readings in due[t].items():
                edge.handle(Delivery(device_id, self.clock.mono_ns(), readings))
            edge.tick()
        for c in self.inv.controls:
            t1, target = self.plans[c.zone_id]["t"][1], rng.choice([19, 20, 21, 22, 22.5, 23, 24, 25])
            self.plans[c.zone_id]["target"] = target if rng.random() < 0.8 else None
            if self.plans[c.zone_id]["target"] is not None:
                doing = "held" if self.gas else "cooling" if t1 > target + 0.5 else "heating" if t1 < target - 0.5 else "idle"
                edge.store.log_climate(control_id=c.control_id, zone_id=c.zone_id, doing=doing, target_c=target, temp_c=t1,
                                       reason=None, session_id=edge.session_id, ts_utc=self.clock.utc())
        edge.store.close()
        self.clock.now_s = START_S + end + 0.5

    def _value(self, quantity: str, zone: str, share: float, left_s: float, noise: bool = True) -> float:
        plan, wobble = self.plans[zone], self.rng.gauss(0, 1) if noise else 0
        if quantity in ("air_temperature", "relative_humidity"):
            a, b = plan["t" if quantity == "air_temperature" else "h"]
            return a + (b - a) * share + wobble * (0.04 if quantity == "air_temperature" else 0.25)
        if quantity == "co2":
            return 700 + 300 * math.sin(self.seed) + wobble * 4
        return (0.35 if self.gas and left_s < 120 else 1.0) + wobble * 0.008

    def _set_temperatures(self) -> None:
        for z, plan in self.plans.items():
            if plan.get("target") is not None:
                self.store.add_setpoint(z, plan["target"])

    def pack(self, question: str, *, focus: Route | None = None, earlier: EvidencePack | None = None,
             photo: str | None = None) -> EvidencePack:
        when = self.when + timedelta(seconds=self.clock.now_s - START_S)
        return PackBuilder(self.store, self.inv, self.policy, self.profile, boot_id="training", now_ns=self.clock.mono_ns(),
                           now_utc=when.isoformat(), clock_ok=self.clock_ok).build(
            question, trigger="event" if focus else "user", focus=focus, earlier=earlier, photo=photo)

    def kind(self, zone_id: str | None) -> str:
        return self.inv.zones[zone_id].plan.kind if zone_id else "other"

    def close(self) -> None:
        self.store.close()
