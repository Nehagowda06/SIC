"""Does planning ahead save money without less comfort? python -m eval.ahead run dev|new, then: python -m eval.ahead score dev|new [--publish]

The buildings are not ours. They come from BOPTEST 0.9.0 (IBPSA, https://github.com/ibpsa/project1-boptest), a public test bench for
building control. Each has detailed walls, windows, equipment, a year of weather, prices, and the usual controller that its makers
built in. BOPTEST also counts energy, cost and discomfort, so neither the building nor the judge was made by us.
EVERYTHING HERE IS SIMULATED. Nothing was measured in a real building.

  dev    other weeks of two buildings. The method was made with these, so their score is not a result.
  new    the two-week periods that BOPTEST itself names for each building, and a third building (radiators and a gas boiler) that the
         method was never tried on. First run when the method was finished. Seen now, so a new claim needs new data.

Before each period the built-in controller runs for 14 days, and the planner learns the room from these. It gets the forecast
of BOPTEST for outdoor temperature, sun and price, and the limits of comfort. Three ways are compared on the same weeks:
  built-in   the controller that the makers of the building put in
  auto       what our app does today: start when the room leaves the range, stop in the middle of it
  ahead      the planner. Once with perfect forecasts, and once with the largest forecast errors that BOPTEST offers

Goals, written before the planner was run on anything:
  1. cost at least 13% lower than built-in, over all new periods, with the price that changes during the day and forecasts with errors
     (13% is what careful field studies found in commercial buildings, https://arxiv.org/abs/2503.05022)
  2. cost at least 10% lower than auto, in the same way
  3. discomfort not higher than built-in: in no period by more than 1 K·h in two weeks
  4. highest electric power not higher than built-in, in the middle of all periods
  5. no command outside of what the equipment allows, and no step without an answer: where no plan is found, auto takes over
  6. a plan takes at most 1 s on a laptop, 19 times out of 20
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import date
from multiprocessing import Pool
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parents[1]
BOPTEST = Path(os.environ.get("BOPTEST", HERE / "data/tools/boptest/src"))
RUNS, OUT = HERE / "data/research/ahead", HERE / "results/ahead.json"
TAG = os.environ.get("TAG", "")          # keeps trial runs of the planner apart
DAY, STEP, LEARN_DAYS, DAYS = 86400, 1800, 14, 14
PRICES = {"constant": "Constant", "dynamic": "Dynamic", "highly_dynamic": "HighlyDynamic"}


@dataclass(frozen=True)
class Building:
    """How to read and steer one building of BOPTEST. `by`: 'target' sets a temperature, as our app does."""

    temp: str
    heat: str | None = None
    cool: str | None = None
    fan: str | None = None                # a fan or pump that runs with either of them, and costs electricity
    heat_price: str = "electric"
    by: str = "target"
    set_heat: str | None = None
    set_cool: str | None = None
    power: str | None = None


BUILDINGS = {
    "bestest_air": Building("zon_reaTRooAir_y", "fcu_reaPHea_y", "fcu_reaPCoo_y", "fcu_reaPFan_y", "gas",
                            set_heat="con_oveTSetHea", set_cool="con_oveTSetCoo"),
    "bestest_hydronic_heat_pump": Building("reaTZon_y", "reaPHeaPum_y", fan="reaPFan_y", by="power", power="oveHeaPumY"),
    "bestest_hydronic": Building("reaTRoo_y", "reaQHea_y", fan="reaPPum_y", heat_price="gas", set_heat="oveTSetHea"),
}
# first day of each period. `new` is taken from the files of BOPTEST itself, in days.json: 7 days before the day they name
DEV = {"bestest_air": (75, 185, 232, 306), "bestest_hydronic_heat_pump": (44, 72, 310)}


def periods(split: str) -> list[tuple[str, str, int]]:
    if split == "dev":
        return [(b, f"day {d}", d) for b, days in DEV.items() for d in days]
    out = []
    for b in BUILDINGS:
        days = json.loads((BOPTEST / f"testcases/{b}/models/days.json").read_text(encoding="utf-8"))
        out += [(b, name.removesuffix("_day"), int(d) - 7) for name, d in days.items()]
    return out


def _case(building: str):
    for p in ("", "kpis", "forecast", "data"):
        sys.path.insert(0, str(BOPTEST / p))
    here = Path(tempfile.mkdtemp())                  # the simulator writes its results where it runs, so each run needs its own folder
    shutil.copy(BOPTEST / "version.txt", here)
    (here / "forecast").symlink_to(BOPTEST / "forecast")
    os.chdir(here)
    import logging
    logging.disable(logging.CRITICAL)
    from testcase import TestCase
    return TestCase(fmupath=str(BOPTEST / f"testcases/{building}/models/wrapped.fmu"))


def _averages(case, points: list[str], start: float, steps: int, step: int = STEP) -> dict[str, np.ndarray]:
    """What was measured, as the average of each step. The temperature is the one at the start of each step."""
    got = case.get_results(points, start, start + steps * step)[2]
    t = np.asarray(got["time"]) - start
    grid = np.arange(0, steps * step, 30.0) + 15
    out = {}
    for p in points:
        fine = np.interp(grid, t, np.asarray(got[p], float))
        out[p] = fine.reshape(steps, -1).mean(axis=1)
        out[p + "@"] = np.interp(np.arange(steps) * step, t, np.asarray(got[p], float))
    return out


def _learn(building: str, start_day: int) -> dict:
    """14 days of the built-in controller before a period. Kept in a file, because every run needs the same."""
    file = RUNS / f"learn-{building}-{start_day}.npz"
    b = BUILDINGS[building]
    points = [p for p in (b.temp, b.heat, b.cool, b.fan) if p]
    if not file.exists():
        case = _case(building)
        begin = max(0, start_day - LEARN_DAYS) * DAY
        steps = (start_day * DAY - begin) // STEP
        case.initialize(begin, 7 * DAY)
        weather = case.get_forecast(["TDryBul", "HGloHor"], start_day * DAY - begin, STEP)[2]
        case.set_step(STEP)
        for _ in range(steps):
            case.advance({})
        got = _averages(case, points, begin, steps)
        np.savez(file, temp=got[b.temp + "@"] - 273.15, outdoor=_mid(weather["TDryBul"])[:steps] - 273.15, sun=_mid(weather["HGloHor"])[:steps],
                 **{n: got[p] / 1000 if p else np.zeros(steps) for n, p in (("heat", b.heat), ("cool", b.cool), ("fan", b.fan))},
                 step_of_day=(np.arange(steps) + begin // STEP) % (DAY // STEP))
    return dict(np.load(file))


def _mid(x) -> np.ndarray:
    x = np.asarray(x, float)
    return (x[:-1] + x[1:]) / 2


def run(job: tuple) -> dict:
    building, name, day, way, price, unsure = job
    sys.path.insert(0, str(HERE / "src"))
    file = RUNS / f"{building}-{day}-{way}-{price}-{unsure}{TAG if way == 'ahead' else ''}.json"
    if file.exists():
        return json.loads(file.read_text(encoding="utf-8"))
    from copilot.contracts import ControlConfig, Profile
    from copilot.edge.auto import Auto, Reading
    from copilot.quality.ahead import Ahead, Past, learn, plan

    import yaml
    rules = yaml.safe_load((HERE / "config/ahead.yaml").read_text(encoding="utf-8"))
    b = BUILDINGS[building]
    past = _learn(building, day) if way == "ahead" else None
    case = _case(building)
    case.set_scenario({"electricity_price": price, "time_period": None, "temperature_uncertainty": unsure or None, "solar_uncertainty": unsure or None, "seed": 1})
    case.initialize(day * DAY, 7 * DAY)
    step = STEP if way != "auto" else 600
    parts = 3 if way == "ahead" and b.by == "power" else 1         # on or off, as in our app: a third of the time on is 10 minutes of 30
    case.set_step(step // parts)
    owed = 0.0
    points = [p for p in (b.temp, b.heat, b.cool, b.fan) if p]
    rules |= json.loads(os.environ.get("TRY", "{}"))
    auto, both = Auto(), [s for s, yes in (("heat", b.heat), ("cool", b.cool)) if yes]
    config = ControlConfig(control_id="c", zone_id="z", driver="sim", channel_id="t", can=both, min_c=5, max_c=35, step_c=0.1)
    temp = float(case.get_results([b.temp], day * DAY, day * DAY)[2][b.temp][0]) - 273.15 if way != "built-in" else None
    full, room, took, fell_back, outside, wrong_way, trace, error = {}, None, [], 0, 0, 0, [], []
    for k in range(DAYS * DAY // step):
        now, u = day * DAY + k * step, {}
        if way != "built-in":
            f = case.get_forecast(["TDryBul", "HGloHor", "LowerSetp[1]", "UpperSetp[1]", f"PriceElectricPower{PRICES[price]}",
                                   *(["PriceGasPower"] if b.heat_price == "gas" else [])],
                                  rules["ahead_steps"] * STEP if way == "ahead" else STEP, STEP)[2]
            lows, highs = np.asarray(f["LowerSetp[1]"]) - 273.15, np.asarray(f["UpperSetp[1]"]) - 273.15
            low, high = float(lows[0]), float(highs[0])
            heat_to = cool_to = share = None
        if way == "auto":
            target, _ = auto.temperature(config, Reading(temp), Profile(temp_min_c=max(5, low), temp_max_c=min(40, high), rh_min_pct=30, rh_max_pct=60))
            if target is not None:
                heat_to, cool_to = (target, None) if temp < target else (None, target)
                share = 1.0 if heat_to is not None and temp < target else 0.0
        if way == "ahead":
            if k % (DAY // STEP) == 0:                          # once a day it learns again
                keep = {n: v[-rules["keep_days"] * rules["steps_a_day"]:] for n, v in past.items()}
                full = {s: max(1e-6, float(np.max(keep[s]))) for s in ("heat", "cool")}
                # what the fan uses for each kWh of heat or cold
                fan = {s: float(keep["fan"][on].sum() / keep[s][on].sum()) if (on := keep[s] > 0.05 * full[s]).any() and full[s] > 1e-3 else 0.0 for s in full}
                keep.pop("fan")
                room = learn(Past(**{**keep, "heat": keep["heat"] / full["heat"] * (full["heat"] > 1e-3), "cool": keep["cool"] / full["cool"] * (full["cool"] > 1e-3)}), rules,
                             room if k // (DAY // STEP) % rules["search_again_days"] else None)
                if room:
                    error.append([round(room.error_c, 2), round(room.still_c, 2), room.slow, room.lag])
            began = time.perf_counter()
            electric = np.asarray(f[f"PriceElectricPower{PRICES[price]}"][:-1], float)
            ahead = Ahead(_mid(f["TDryBul"]) - 273.15, _mid(f["HGloHor"]), np.maximum(lows[1:], lows[:-1]), np.minimum(highs[1:], highs[:-1]),
                          (np.asarray(f["PriceGasPower"][:-1], float) if b.heat_price == "gas" else electric) + fan["heat"] * electric, electric * (1 + fan["cool"]),
                          (np.arange(rules["ahead_steps"]) + now // STEP) % rules["steps_a_day"])
            p = None
            if room and room.error_c <= rules["most_error_c"]:
                add = {"temp": temp, "outdoor": ahead.outdoor[0], "sun": ahead.sun[0], "heat": 0.0, "cool": 0.0, "step_of_day": ahead.step_of_day[0]}
                with_now = {n: np.append(v[-rules["keep_days"] * rules["steps_a_day"]:], add[n]) for n, v in past.items() if n != "fan"}
                with_now["heat"], with_now["cool"] = with_now["heat"] / full["heat"], with_now["cool"] / full["cool"]
                p = plan(room, Past(**with_now), ahead, full["heat"], full["cool"], rules)
            took.append(time.perf_counter() - began)
            if p is None or not p.solved:
                fell_back += 1
            if p is not None:
                share = float(p.heat[0])
                heat_to = float(np.clip(p.temp[0], low, high)) if p.heat[0] > 0.02 else None
                cool_to = float(np.clip(p.temp[0], low, high)) if p.cool[0] > 0.02 else None
                trace.append([round(temp, 2), round(float(p.temp[0]), 2), round(share, 2), round(float(p.cool[0]), 2)])
        if way != "built-in":
            if b.by == "power":
                share = float(share or 0.0)
                outside += not 0 <= share <= 1
                wrong_way += share >= 0.05 and temp > max(highs[:2])
                u = {b.power + "_u": share, b.power + "_activate": 1}
            else:
                # without a plan to heat, the lower limit stays set: the building's own thermostat keeps it
                u = {b.set_heat + "_u": 273.15 + max(5, heat_to if heat_to is not None else float(max(lows[:2]))), b.set_heat + "_activate": 1}
                if b.set_cool:
                    u |= {b.set_cool + "_u": 273.15 + min(35, cool_to if cool_to is not None else float(min(highs[:2]))), b.set_cool + "_activate": 1}
                outside += any(not 278.15 <= v <= 308.15 for n, v in u.items() if n.endswith("_u"))
        if parts > 1:
            owed = min(1.0, owed + share)
        for i in range(parts):
            if parts > 1:
                on = owed >= (0.5 if i else 1) / parts
                owed -= on / parts
                u[b.power + "_u"] = float(on)
            status, message, got = case.advance(u)
        if status != 200:
            raise RuntimeError(message)
        temp = float(got[b.temp]) - 273.15
        if way == "ahead":
            m = _averages(case, points, now, 1)
            row = {"temp": m[b.temp + "@"][0] - 273.15, "outdoor": ahead.outdoor[0], "sun": ahead.sun[0], **{n: m[p][0] / 1000 if p else 0.0 for n, p in (("heat", b.heat), ("cool", b.cool), ("fan", b.fan))},
                   "step_of_day": ahead.step_of_day[0]}
            past = {n: np.append(v, row[n]) for n, v in past.items()}
    k, cost = case.cal, {}
    for p, scenario in PRICES.items():
        k.initialize()                               # it adds up from where it stopped the last time
        cost[p] = float(k.get_cost(scenario=scenario))
    k.initialize()
    out = {"building": building, "period": name, "day": day, "way": way, "price": price, "forecast_errors": unsure or "none",
           "cost": cost, "energy": float(k.get_energy()),
           "discomfort": float(k.get_thermal_discomfort()),
           "peak": float(k.get_peak_electricity() or 0), "steps": DAYS * DAY // step, "no_plan": fell_back, "commands_outside": int(outside), "heated_when_too_warm": int(wrong_way),
           "plan_s": [round(float(np.quantile(took, q)), 3) for q in (0.5, 0.95, 1)] if took else None, "model": error, "trace": trace}
    file.write_text(json.dumps(out), encoding="utf-8")
    return out


def jobs(split: str) -> list[tuple]:
    out = []
    for p in periods(split):
        out += [(*p, "built-in", "dynamic", ""), (*p, "auto", "dynamic", ""), (*p, "ahead", "dynamic", "high"), (*p, "ahead", "dynamic", "")]
        out += [(*p, "ahead", "highly_dynamic", "high")] if split == "new" else []
    return out


def score(split: str) -> dict:
    """Each period counts the same. A change of -10 % means 10 % less than the other way."""
    done = {(j[0], j[2], j[3], j[4], j[5]): run(j) for j in jobs(split)}
    rows, prices = [], ("dynamic", "highly_dynamic") if split == "new" else ("dynamic",)
    for building, name, day in periods(split):
        built, auto = done[building, day, "built-in", "dynamic", ""], done[building, day, "auto", "dynamic", ""]
        for price, unsure in [(p, "high") for p in prices] + [("dynamic", "")]:
            a = done[building, day, "ahead", price, unsure]
            rows.append({"building": building, "period": name, "price": price, "forecast_errors": a["forecast_errors"],
                         "cost": {w: round(r["cost"][price], 4) for w, r in (("built-in", built), ("auto", auto), ("ahead", a))},
                         "cost_change": {w: round(a["cost"][price] / r["cost"][price] - 1, 3) for w, r in (("built-in", built), ("auto", auto))},
                         "energy_change": {w: round(a["energy"] / r["energy"] - 1, 3) for w, r in (("built-in", built), ("auto", auto))},
                         "discomfort_kh": {w: round(r["discomfort"], 2) for w, r in (("built-in", built), ("auto", auto), ("ahead", a))},
                         "peak_change": {w: round(a["peak"] / r["peak"] - 1, 3) if r["peak"] else None for w, r in (("built-in", built), ("auto", auto))},
                         "no_plan": a["no_plan"], "steps": a["steps"], "commands_outside": a["commands_outside"], "heated_when_too_warm": a.get("heated_when_too_warm"), "plan_s_95": a["plan_s"][1],
                         "error_of_a_day_c": a["model"][0][0] if a["model"] else None, "nothing_changes_error_c": a["model"][0][1] if a["model"] else None})

    def mean(what, other, rows):
        v = [r[what][other] for r in rows if r[what][other] is not None]
        return round(sum(v) / len(v), 3) if v else None

    out = {"simulated": "everything: buildings, weather, prices, equipment. BOPTEST 0.9.0", "periods": len(periods(split)), "days_each": DAYS}
    for label, price, errors in (("main", "dynamic", "high"), ("market price", "highly_dynamic", "high"), ("perfect forecasts", "dynamic", "none")):
        some = [r for r in rows if (r["price"], r["forecast_errors"]) == (price, errors)]
        if some:
            out[label] = {
                "price": price, "forecast_errors": errors,
                "cost_change": {w: mean("cost_change", w, some) for w in ("built-in", "auto")},
                "cost_change_by_building": {b: {w: mean("cost_change", w, [r for r in some if r["building"] == b]) for w in ("built-in", "auto")}
                                            for b in BUILDINGS if any(r["building"] == b for r in some)},
                "energy_change": {w: mean("energy_change", w, some) for w in ("built-in", "auto")},
                "discomfort_kh": {w: round(sum(r["discomfort_kh"][w] for r in some) / len(some), 2) for w in ("built-in", "auto", "ahead")},
                "worst_extra_discomfort_kh": round(max(r["discomfort_kh"]["ahead"] - r["discomfort_kh"]["built-in"] for r in some), 2),
                "peak_change_middle": {w: round(float(np.median([r["peak_change"][w] for r in some if r["peak_change"][w] is not None])), 3) for w in ("built-in", "auto")},
                "no_plan": sum(r["no_plan"] for r in some), "steps": sum(r["steps"] for r in some), "commands_outside": sum(r["commands_outside"] for r in some),
                "plan_s_95_slowest": max(r["plan_s_95"] for r in some)}
    return out | {"by_period": rows}


def goals(s: dict) -> dict[str, bool]:
    m = s["main"]
    return {"1 cost 13% below built-in": m["cost_change"]["built-in"] <= -0.13, "2 cost 10% below auto": m["cost_change"]["auto"] <= -0.10,
            "3 discomfort not higher": m["worst_extra_discomfort_kh"] <= 1, "4 peak not higher": m["peak_change_middle"]["built-in"] <= 0,
            "5 no command outside": m["commands_outside"] == 0, "6 a plan within 1 s": m["plan_s_95_slowest"] <= 1}


def _learn_job(a):
    return _learn(*a) and None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("run", "score"))
    ap.add_argument("split", choices=("dev", "new"))
    ap.add_argument("--only", default="")
    ap.add_argument("--publish", action="store_true")
    a = ap.parse_args()
    RUNS.mkdir(parents=True, exist_ok=True)
    todo = [j for j in jobs(a.split) if a.only in f"{j[0]} {j[3]} {j[5]}"]
    if a.what == "run":
        with Pool(7, maxtasksperchild=1) as pool:
            pool.map(_learn_job, sorted({(j[0], j[2]) for j in todo}), chunksize=1)
            for r in pool.imap_unordered(run, todo, chunksize=1):
                print(r["building"][:22], r["day"], r["way"], r["price"], r["forecast_errors"], "cost", round(r["cost"][r["price"]], 4), "discomfort", round(r["discomfort"], 2),
                      "peak", round(r["peak"], 4), "no plan", r["no_plan"], r["plan_s"], r["model"][:1], flush=True)
    else:
        result = score(a.split)
        print(json.dumps({k: v for k, v in result.items() if k != "by_period"}, indent=1))
        for name, met in goals(result).items():
            print("met    " if met else "NOT MET", name)
        if a.publish and TAG:                            # the same periods again, after a mistake was found in them: kept apart, and no test
            kept = json.loads(OUT.read_text(encoding="utf-8"))
            kept["same_periods_after_the_fix"] = {k: v for k, v in result.items() if k in ("main", "market price", "perfect forecasts")} | {
                "note": "Not a test: the mistake was found in these periods", "goals": goals(result),
                "heated_when_too_warm": sum(r["heated_when_too_warm"] or 0 for r in result["by_period"])}
            OUT.write_text(json.dumps(kept, indent=1), encoding="utf-8", newline="\n")
        elif a.publish:
            frozen = subprocess.run(["git", "log", "-1", "--format=%h", "--", "config/ahead.yaml", "src/copilot/quality/ahead.py"], capture_output=True, text=True, cwd=HERE).stdout.strip()
            OUT.write_text(json.dumps({"rules_frozen_in_commit": frozen, "date": date.today().isoformat(), **result, "goals": goals(result)}, indent=1), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
