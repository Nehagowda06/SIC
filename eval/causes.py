"""Does the app find the cause of a fault by itself? python -m eval.causes [--seeds 10] [--publish]

Each case hides one cause in a simulated flat, with a random strength and often something else going on, such as a shower.
The edge process, the checks, the fault list and the investigator are the real ones, and none of them is told the cause.
"Before" is what the app did until 2026-12-30: the same list of usual causes every time, in the same order.
We wrote both the cases and the rules, so real buildings will be harder.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from copilot.api import work
from copilot.api.building import Building, Home
from copilot.api.service import Service
from copilot.policy import Policy, load_policy
from copilot.sensors.sim import Signal

from .more import Flat
from .world import START_S

OUT = Path("results/causes.json")
ROOMS = ("living", "bedroom")
GIVE_UP_MIN = 45

# case -> (kinds of fault it may show up as, causes that are right, the first cause of the old list for that fault)
CASES = {
    "window open": (("equipment_no_help",), ("open_window",), "open_window"),
    "unit without effect": (("equipment_no_help",), ("no_effect",), "open_window"),
    "thermometer frozen": (("equipment_no_help", "stuck"), ("sensor_wrong", "hangs"), "hangs"),
    "whole flat heats up": (("equipment_no_help",), ("heat_outside",), "open_window"),
    "loose wire": (("sensor_silent",), ("loose_wire",), "loose_wire"),
    "shared supply gone": (("sensor_silent",), ("no_power",), "loose_wire"),
    "sensor broken": (("sensor_silent",), ("broken",), "loose_wire"),
    "wrong pin": (("sensor_silent",), ("wrong_setup",), "loose_wire"),
    "sensor hangs": (("stuck",), ("hangs",), "hangs"),
    "steady room": (("stuck",), ("steady_room",), "hangs"),
}


class Case:
    def __init__(self, policy: Policy, folder: Path, name: str, seed: int):
        self.rng, self.name, db = random.Random(f"{name}{seed}"), name, str(folder / f"{name}-{seed}.db".replace(" ", "-"))
        self.flat, began = Flat(policy, db, seed), datetime.now(timezone.utc)
        clock = self.flat.clock
        clock.utc = lambda: (began + timedelta(seconds=clock.now_s - START_S)).isoformat(timespec="milliseconds")
        work.utc_now = clock.utc                       # the caretaker lives in the same made-up time
        self.building = Building("Eval", [Home("flat", "Flat", None, Service(db, policy, [], clock))], now=lambda: clock.now_s)
        self.keeper = work.Caretaker(self.building)

    def inject(self, channel_id: str, kind: str, value=None, seconds: float = 7200) -> None:
        self.flat.sensor(channel_id).inject(channel_id, kind, value, seconds)

    def device(self, room: str, kind: str = "dropout", seconds: float = 7200) -> None:
        for quantity in ("temp", "rh"):
            self.inject(f"{room}.{quantity}", kind, None, seconds)

    def start(self) -> None:
        """Hide the cause. Nothing in here is visible to the system except through its sensors."""
        rng, f, room, name = self.rng, self.flat, self.rng.choice(ROOMS), self.name
        up = lambda low, high: rng.uniform(low, high)  # noqa: E731
        if name == "wrong pin":
            self.device(room)
        f.run(600)
        if rng.random() < 0.4:                         # somebody takes a shower meanwhile
            self.inject("bathroom.rh", "ramp", up(8, 20), 1800)
        if name in ("window open", "unit without effect", "thermometer frozen", "whole flat heats up"):
            unit = next(t for t in f.edge.climate.thermostats if t.config.zone_id == room).driver
            full = unit._rate
            unit._rate = 0.0
            self.inject(f"{room}.temp", "hold", up(27, 31))
            f.run(120)
            if name == "window open":
                unit._rate = full * up(0, 0.03)       # with more it still reaches the temperature, and nothing is wrong
                self.inject(f"{room}.temp", "ramp", up(-0.5, 2.5), 3000)
                self.inject(f"{room}.rh", "ramp", rng.choice((-1, 1)) * up(8, 22), 2400)
            elif name == "unit without effect":
                self.inject(f"{room}.rh", "ramp", up(-3, 3), 2400)
            elif name == "thermometer frozen":
                unit._rate = full
                self.inject(f"{room}.temp", "stuck")
            else:
                unit._rate = full * up(0, 0.15)
                for other in {z.split(".")[0] for z in (c.channel_id for c in f.inv.channels) if z.endswith(".temp")}:
                    self.inject(f"{other}.temp", "ramp", up(2, 5), 3000)
            f.people.add_setpoint(room, 22)
        elif name == "loose wire":
            for _ in range(rng.randint(3, 8)):
                self.inject(f"{room}.temp", "dropout", None, up(8, 25))
                if rng.random() < 0.5:                 # both values share the data wire
                    self.inject(f"{room}.rh", "dropout", None, up(8, 25))
                f.run(up(60, 240))
            self.device(room)
        elif name == "shared supply gone":
            for z in {*ROOMS, rng.choice(("kitchen", "bathroom"))}:
                self.device(z)
        elif name == "sensor broken":
            self.device(room)
        elif name in ("sensor hangs", "steady room"):
            if name == "sensor hangs":
                self.inject(f"{room}.temp", "stuck")
            else:
                driver = f.sensor(f"{room}.temp")
                for q in ("temp", "rh"):
                    driver._signals[f"{room}.{q}"] = Signal(base=driver._signals[f"{room}.{q}"].base)

    def result(self) -> dict | None:
        """The first work order for this fault, and how long after the start it came."""
        kinds, began = CASES[self.name][0] if self.name in CASES else (), self.flat.clock.now_s
        for _ in range(GIVE_UP_MIN * 2):
            self.flat.run(30)
            self.keeper.look()
            orders = self.keeper.page()["homes"][0]["orders"]
            for o in reversed(orders):
                if o["kind"] in kinds:
                    return o | {"minutes": round((self.flat.clock.now_s - began) / 60, 1)}
        return None

    def close(self) -> None:
        self.flat.close()
        self.building.close()


def run(policy: Policy, folder: Path, seeds: int, start: int = 0, log=print) -> dict:
    cases, real_now = {}, work.utc_now
    verdicts: dict[str, list[bool]] = defaultdict(list)
    before = after = found = of = 0
    try:
        for name, (_, right, old) in CASES.items():
            rows, said = [], defaultdict(int)
            for seed in range(start, start + seeds):
                c = Case(policy, folder, name, seed)
                c.start()
                o = c.result()
                c.close()
                rows.append(o)
                if o:
                    first = o["found"]["causes"][0]["cause"]
                    verdicts[o["found"]["verdict"]].append(first in right)
                    said[first] += 1
            ok = sum(bool(o) and o["found"]["causes"][0]["cause"] in right for o in rows)
            cases[name] = {"runs": seeds, "noticed": sum(o is not None for o in rows), "right": ok, "said": dict(said)}
            of, found, after, before = of + seeds, found + cases[name]["noticed"], after + ok, before + seeds * (old in right)
            log(f"{name}: {cases[name]}")
        healthy, hours = 0, 0
        for seed in range(start, start + seeds):
            c = Case(policy, folder, "healthy", seed)
            c.flat.people.set_auto(seed % 2 == 0)
            for _ in range(120):
                c.flat.run(30)
                c.keeper.look()
            hours += 1
            healthy += len(c.keeper.page()["homes"][0]["orders"])
            c.close()
    finally:
        work.utc_now = real_now
    share = lambda n, d: round(n / d, 4) if d else None  # noqa: E731
    return {"measured_on": "simulated sensors, no language model", "seeds": [start, start + seeds - 1], "runs": of, "noticed": share(found, of),
            "first_cause_right": share(after, of), "before": share(before, of),
            "by_verdict": {v: {"right": sum(x), "of": len(x)} for v, x in sorted(verdicts.items())},
            "orders_in_healthy_homes": healthy, "healthy_hours": hours, "cases": cases}


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m eval.causes")
    p.add_argument("--seeds", type=int, default=10, help="runs of each case, each with other random strengths")
    p.add_argument("--first", type=int, default=0, help="the first seed. 0 to 99 were used while writing the rules")
    p.add_argument("--publish", action="store_true", help=f"write {OUT}")
    args = p.parse_args()
    logging.disable(logging.CRITICAL)                  # the edge process would print every simulated alert
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        r = run(load_policy(), Path(folder), args.seeds, args.first)
    print(json.dumps({k: v for k, v in r.items() if k != "cases"}, indent=2))
    if args.publish:
        r["date"] = datetime.now().date().isoformat()
        OUT.write_text(json.dumps(r, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
