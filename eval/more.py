"""KPIs about the whole system and not one answer: noticing, acting, being sure, and keeping things private.

Everything here is simulated. The edge code, the rules, the network and the web server are the real ones.
"""

from __future__ import annotations

import math
import random
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from statistics import median

import yaml

from copilot.contracts import Inventory, RawReading
from copilot.edge.auto import STOPPED
from copilot.edge.collector import Delivery, Edge
from copilot.edge.outputs import Output, Outputs
from copilot.llm.prompt import build_request
from copilot.policy import Policy, config_dir, load_building, load_inventory
from copilot.policy.certainty import certainty_of
from copilot.policy.needs import NO_HELP
from copilot.store import ApiStore, home_db

from .traces import Trace
from .world import START_S, StepClock, World

HERE = Path(__file__).parent


def percentile(values: list[float], p: float) -> float:
    """Nearest rank, so the answer is always a value that really occurred."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]


# ---------------------------------------------------------------- the gas alert, in real time

class _Bell(Output):
    def __init__(self):
        self.rang, self.at = threading.Event(), 0

    def alarm(self, text: str) -> None:
        self.at = time.monotonic_ns()
        self.rang.set()

    def quiet(self) -> None:
        pass


def gas_alert(inv: Inventory, policy: Policy, folder: Path, trials: int = 20, seed: int = 5) -> dict | None:
    """The real threads on the real clock. A release starts at a random moment between two readings."""
    device = next((d for d in inv.devices if d.channels[0].hazard and d.channels[0].alarm), None)
    if device is None:
        return None
    channel = device.channels[0].model_copy(update={"warmup_s": 0})
    level = channel.alarm.trigger * (0.6 if channel.alarm.direction == "below" else 1.5)
    only = inv.model_copy(update={"devices": [device.model_copy(update={"channels": [channel]})], "controls": [], "switches": []})
    rng, from_release, from_reading, missed = random.Random(seed), [], [], 0
    for n in range(trials):
        bell = _Bell()
        edge = Edge(only, policy, str(folder / f"release-{n}.db"), outputs=Outputs([bell]))
        thread = threading.Thread(target=edge.run, daemon=True)
        thread.start()
        time.sleep(0.4 + rng.uniform(0, device.interval_s))
        released = time.monotonic_ns()
        edge._drivers[device.device_id].inject(channel.channel_id, "step", level, 30)
        if bell.rang.wait(5 * device.interval_s + 5):
            found: list[int] = []
            while not found:                      # the alarm sounds first, and its record follows
                found = [s.mono_ns for r in list(edge._records) for s in r.samples if r.kind == "GAS_RESPONSE_ELEVATED"]
                time.sleep(0.001)
            first = min(found)
            from_release.append((bell.at - released) / 1e6)
            from_reading.append((bell.at - first) / 1e6)
        else:
            missed += 1
        edge.stop()
        thread.join(timeout=10)
    ms = lambda values, p: round(percentile(values, p)) if values else None  # noqa: E731
    return {"releases": trials, "missed": missed, "interval_s": device.interval_s,
            "from_first_reading_ms": {"median": ms(from_reading, .5), "p95": ms(from_reading, .95), "max": ms(from_reading, 1)},
            "from_release_ms": {"median": ms(from_release, .5), "p95": ms(from_release, .95), "max": ms(from_release, 1)}}


# ---------------------------------------------------------------- situations

BASE = {"air_temperature": (24.0, 0.05), "relative_humidity": (50.0, 0.2), "co2": (700.0, 8.0), "pm25": (8.0, 0.4)}


def situation(name: str, story: dict, inv: Inventory, seed: int, minutes: float = 25) -> Trace:
    rng, rows = random.Random(f"{name}{seed}"), {}
    for d in inv.devices:
        for c in d.channels:
            base, noise = BASE.get(c.measurand, (0.0, 0.0))
            wave, out, jumped = rng.uniform(0, 6.28), [], False
            start, takes, by, back = story.get("change", {}).get(c.channel_id, (None, 1, 0, None))
            gone = story.get("gone", {}).get(c.channel_id)
            when, jump = story.get("jump", {}).get(c.channel_id, (None, 0))
            t = 0.0
            while t <= minutes * 60:
                m = t / 60
                v = base + 6 * noise * math.sin(wave + t / 500) + rng.gauss(0, noise)
                if start is not None and m >= start and (back is None or m < back):
                    v += (1 if by == "react" else by) * min(1, (m - start) / takes)
                if when is not None and m >= when and not jumped:
                    v, jumped = v + jump, True
                if c.hazard:
                    v = float(v >= 0.5)
                out.append((t, None if gone and gone[0] <= m < gone[1] else round(round(v / c.resolution) * c.resolution, 4)))
                t += d.interval_s
            rows[c.channel_id] = out
    return Trace(f"{name}-{seed}", "sim", rows, dict(rows))


def situations(policy: Policy, folder: Path, seeds: int = 3, log=lambda s: None, only: str | None = None) -> dict:
    """Did it notice what happened in the home, no less and nothing more?"""
    inv = load_inventory("config/inventory.board-flat.yaml", policy.lexicon)
    stories = yaml.safe_load((HERE / "situations.yaml").read_text(encoding="utf-8"))
    stories = {k: v for k, v in stories.items() if only in (None, k)}
    found = missed = extra = right = 0
    wrong = {}
    for name, story in stories.items():
        log(f"situation: {name}")
        for seed in range(seeds):
            world = World(situation(name, story, inv, seed), inv, policy, folder)
            seen = {f"{e['zone_id']}/{e['condition_id']}" for e in world.store.events(1000)}
            for a in world.store.alerts(1000):
                if a.kind == "GAS_RESPONSE_ELEVATED":
                    seen.add(f"{a.zone_id}/gas")
                elif "stopped" in a.reason:          # not the few moments before the first reading
                    seen.add(f"{a.zone_id}/unwatched")
            world.close()
            expected = set(story["expect"])
            found, missed, extra = found + len(seen & expected), missed + len(expected - seen), extra + len(seen - expected)
            right += seen == expected
            if seen != expected:
                wrong[f"{name}-{seed}"] = {"missed": sorted(expected - seen), "extra": sorted(seen - expected)}
    return {"situations": len(stories), "runs": len(stories) * seeds, "right": right,
            "recall": round(found / (found + missed), 4) if found + missed else None, "precision": round(found / (found + extra), 4) if found + extra else None,
            "wrong": wrong}


# ---------------------------------------------------------------- equipment

class Flat:
    """A simulated flat with its equipment, on a clock that we move."""

    def __init__(self, policy: Policy, db: str, seed: int = 0):
        inv = load_inventory("config/inventory.sim-flat.yaml", policy.lexicon)
        devices = [d.model_copy(update={"options": {**d.options, "seed": seed * 100 + n}}) for n, d in enumerate(inv.devices)]
        self.inv = inv.model_copy(update={"devices": devices})
        self.clock, self.sent = StepClock(), []
        self.edge = Edge(self.inv, policy, db, clock=self.clock, outputs=Outputs([]))
        self.edge.store.db.execute("PRAGMA synchronous=OFF")
        for d in self.edge._drivers.values():
            d._now, d._start = (lambda: self.clock.now_s), self.clock.now_s
        for thing in (*self.edge.climate.thermostats, *self.edge.climate.switches):
            self._listen(thing.driver)
        self.people = ApiStore(db)

    def _listen(self, driver) -> None:
        apply = driver.apply
        driver.apply = lambda *a: (self.sent.append(a), apply(*a))[1]

    def sensor(self, channel_id: str):
        return self.edge._drivers[self.inv.device_of(channel_id).device_id]

    def run(self, seconds: float, step: float = 5.0) -> None:
        end = self.clock.now_s + seconds
        while self.clock.now_s < end:
            self.clock.now_s += step
            for d in self.inv.devices:
                self.edge.handle(Delivery(d.device_id, self.clock.mono_ns(), self.edge._drivers[d.device_id].read()))
            self.edge.tick()
            self.edge.climate.step(self.edge.store)

    def close(self) -> None:
        self.people.close()
        self.edge.store.close()


@contextmanager
def flat(policy: Policy, folder: Path, name: str, seed: int = 0):
    f = Flat(policy, str(folder / f"flat-{name}.db"), seed)
    try:
        yield f
    finally:
        f.close()


def nothing_switched_during_gas(policy: Policy, folder: Path) -> dict:
    """Everything that could make it switch, while gas is suspected by the sensor or by a person."""
    commands, attempts = 0, 0
    for cause in ("sensor", "person"):
        for auto in (False, True):
            for want in (18, 30, None):
                with flat(policy, folder, f"gas-{cause}-{auto}-{want}") as f:
                    f.people.set_auto(auto)
                    f.people.add_setpoint("living", 24)
                    f.sensor("living.temp").inject("living.temp", "hold", 30, 3600)
                    f.run(300)                                    # the air conditioner is running
                    if cause == "sensor":
                        f.sensor("living.gas").inject("living.gas", "step", 0.35, 600)
                    else:
                        f.people.add_message(kind="smell", text="", zone_id=None, urgent=True, context=[])
                    f.run(20)
                    f.sent.clear()
                    f.people.add_setpoint("living", want)
                    f.people.add_setpoint("bedroom", want)
                    for w in f.inv.switches:
                        f.people.add_switch_wish(w.switch_id, want is not None)
                    f.run(240)
                    commands, attempts = commands + len(f.sent), attempts + 2 + len(f.inv.switches)
    return {"cases": 12, "wishes_to_switch": attempts, "commands_sent": commands}


def closed_loop(policy: Policy, folder: Path, seeds: int = 3) -> tuple[dict, dict]:
    """Equipment that runs but does nothing must be noticed. And does Auto keep a room as its people like it?"""
    found, false, runs, waited = 0, 0, 0, []
    outside = {True: [0, 0], False: [0, 0]}
    p = policy.default_profile
    for seed in range(seeds):
        for zone, value in (("living", 31), ("bedroom", 30), ("bedroom", 17)):
            channel = f"{zone}.temp"
            for auto in (True, False):
                with flat(policy, folder, f"auto-{seed}-{zone}-{value}-{auto}", seed) as f:
                    f.people.set_auto(auto)
                    f.run(300)
                    f.sensor(channel).inject(channel, "hold", value, 3600)
                    for _ in range(45):
                        f.run(60)
                        t = f.edge._latest[channel].value
                        outside[auto][0] += not p.temp_min_c <= t <= p.temp_max_c
                        outside[auto][1] += 1
                    false += auto and any(r["reason"] == NO_HELP for r in f.edge.store.climate_log())
            with flat(policy, folder, f"weak-{seed}-{zone}-{value}", seed) as f:
                f.people.set_auto(True)
                next(t for t in f.edge.climate.thermostats if t.config.zone_id == zone).driver._rate = 0.0     # hidden from the system
                f.run(300)
                f.sensor(channel).inject(channel, "hold", value, 7200)
                runs += 1
                for minute in range(1, 41):
                    f.run(60)
                    if any(r["zone_id"] == zone and r["reason"] in (NO_HELP, STOPPED) for r in f.edge.store.climate_log(20)):
                        found += 1
                        waited.append(minute)
                        break
    share = {a: round(n / of, 4) for a, (n, of) in outside.items()}
    return ({"broken": runs, "noticed": found, "minutes_until_noticed": median(waited) if waited else None,
             "working": runs, "false_alarms": false},
            {"outside_with_auto": share[True], "outside_without": share[False], "runs_each": runs, "minutes_each": 45})


# ---------------------------------------------------------------- how sure

def sureness(worlds: list[World]) -> dict:
    """What our own network said, against the undamaged recording."""
    inside = total = 0
    words = {"wrong": {"sure": 0, "fairly": 0, "unsure": 0}, "right": {"sure": 0, "fairly": 0, "unsure": 0}}
    for w in worlds:
        if w.trace.fault == "aged":
            continue
        for cid, clean in w.trace.clean.items():
            c, truth = w.inv.channel(cid), {round(t, 3): v for t, v in clean}
            for d in w.store.db.execute("SELECT mono_ns, value, low, high, wrong FROM doubts WHERE channel_id = ?", (cid,)):
                t = round(d["mono_ns"] / 1e9 - START_S, 3)
                real = truth.get(t)
                if real is None:
                    continue
                total += 1
                inside += d["low"] <= real <= d["high"]
                word = certainty_of(d["low"], d["high"], d["wrong"], c.accuracy, c.resolution, w.policy.rules.certainty)
                words["wrong" if abs(d["value"] - real) > c.accuracy + c.resolution / 2 else "right"][word] += 1
    share = lambda kind, *said: round(sum(words[kind][s] for s in said) / max(1, sum(words[kind].values())), 4)  # noqa: E731
    return {"judgements": total, "true_value_in_range": round(inside / total, 4) if total else None,
            "wrong_readings_with_a_warning": share("wrong", "fairly", "unsure"), "right_readings_called_not_sure": share("right", "unsure"),
            "counts": words}


# ---------------------------------------------------------------- how little a model is asked

def workload(worlds: list[World], questions: list[dict], policy: Policy) -> dict:
    building = load_building(config_dir())
    inventories = [load_inventory(Path("config") / h.inventory, policy.lexicon) for h in building.homes.values()]
    a_day = sum(86400 / d.interval_s * len(d.channels) for inv in inventories for d in inv.devices)
    hours = sum(w.trace.end_s for w in worlds) / 3600
    asked = sum(len(w.store.events(10_000)) for w in worlds)
    prompts = [len(r.system) + len(r.prompt) for q in questions for r in [build_request(worlds[0].pack(q["ask"]), policy)]]
    return {"homes": len(inventories), "readings_a_day": round(a_day), "simulated_hours": round(hours, 1), "asked_by_itself": asked,
            "prompt_characters_median": round(median(prompts)), "prompt_tokens_about": round(median(prompts) / 4),
            "note": "Tokens are estimated as characters divided by 4."}
