"""Does the app find faults in central air units? python -m eval.air_unit dev|lab|new [--publish]

The data are the public fault sets of Lawrence Berkeley National Laboratory (doi 10.25984/1881324). None of it is ours.
  dev    two simulated units. Rules were developed on these, so their score is not a result.
  lab    three real units in laboratories, with faults that people built in
  new    a simulated unit with 20 faults and one healthy year, each a year long. First opened when the rules were finished.
One day of one unit is one case, as in the data. A day counts as found when any rule is broken. The first cause is scored too.
"Before" is the plain alarm most buildings have: supply air more than 2 degC off its target for an hour while the unit runs.
In "new" four files are the same recording under four names, twice, so each recording counts once. We noticed that only
after the first run, which counted the copies: its score is kept in results/air_unit.json as `with_copies`.
Days on which the unit never ran long enough to judge are counted on their own.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from datetime import date
from pathlib import Path

from copilot.api.investigate import rank
from copilot.contracts import AirUnitDesign, Finding
from copilot.policy import Policy, load_policy
from copilot.quality import air_unit

SMALL, NEW = Path("data/research/lbnl/figshare"), Path("data/research/sdahu/SDAHU.zip")
OUT = Path("results/air_unit.json")

# From the documentation of the data: the control of each unit, and what was wrong on which day.
OFFICE = AirUnitDesign(damper_min=0.14, free_cooling_below_c=15.6)
IOWA = AirUnitDesign(damper_min=0.40, free_cooling_below_c=18.3)
CELL = AirUnitDesign(damper_min=0.15, free_cooling_below_return_c=2.0)
NEW_UNIT = AirUnitDesign(damper_min=0.10, free_cooling_below_c=15.6, free_cooling_above_c=1.0)


def _days(month_year: str, days: str) -> list[str]:
    month, year = month_year.split("/")
    return [f"{month}/{d}/{year}" for d in days.split()]


def _truth(**parts: list[str]) -> dict[str, str]:
    return {day: part for part, days in parts.items() for day in days}


SETS = {
    "dev": {
        "MZVAV-1": (OFFICE, {}),                    # every fault in it is the outdoor sensor
        "MZVAV-2-2": (IOWA, _truth(damper=["2/12/2008", *_days("5/2008", "7 8"), *_days("9/2007", "5 6")],
                                   heating_valve=_days("8/2007", "28 29 30"),
                                   cooling_valve=["5/6/2008", "8/31/2007", "5/15/2008", *_days("9/2007", "1 2")]))},
    "lab": {
        "MZVAV-2-1": (IOWA, _truth(heating_valve=_days("8/2007", "28 29"))),
        "SZCAV": (CELL, _truth(damper=_days("3/2017", "18 19 20 21"), heating_valve=_days("3/2017", "22 23 24 25 26"),
                               cooling_valve=_days("3/2017", "11 12 31 15 16"))),
        "SZVAV": (CELL, _truth(damper=_days("9/2017", "18 19"), heating_valve=_days("9/2017", "14 15 12"),
                               cooling_valve=_days("9/2017", "22 11")))},
}
LEARN_DAYS = 120                                    # the healthy year begins with these: winter and spring
LEARN_DEV = {"MZVAV-1": 13}                          # its first two healthy weeks. The laboratory units have too few good days
UNCLEAR = {("MZVAV-2-1", "8/30/2007")}              # the document says faulty, the label in the file says healthy

NAMES = {"supply": "Supply Air Temperature", "supply_set": "Supply Air Temperature Set Point", "outdoor": "Outdoor Air Temperature",
         "mixed": "Mixed Air Temperature", "return": "Return Air Temperature", "fan": "Supply Air Fan Status",
         "cooling": "Cooling Coil Valve Control Signal", "heating": "Heating Coil Valve Control Signal",
         "damper": "Outdoor Air Damper Control Signal", "occupied": "Occupancy Mode Indicator",
         "set_heat": "Supply Air Temperature Heating Set Point", "set_cool": "Supply Air Temperature Cooling Set Point",
         "truth": "Fault Detection Ground Truth"}
SHORT = {"supply": "SA_TEMP", "supply_set": "SA_TEMPSPT", "outdoor": "OA_TEMP", "mixed": "MA_TEMP", "return": "RA_TEMP",
         "fan": "SF_SPD_DM", "cooling": "CHWC_VLV_DM", "heating": "HWC_VLV_DM", "damper": "OA_DMPR_DM", "occupied": "SYS_CTL"}
WARM = {"supply", "supply_set", "outdoor", "mixed", "return", "set_heat", "set_cool"}


def _read(lines, names: dict[str, str], minutes: int) -> Iterator[tuple[str, list[air_unit.Step], bool]]:
    """(day, averages, was it labelled as faulty)"""
    rows = csv.reader(lines)
    head = [h.strip().removeprefix("AHU: ").strip() for h in next(rows)]
    where = {k: head.index(n) for k, n in names.items() if n in head}
    if missing := {"supply", "mixed", "outdoor", "return", "fan", "cooling", "damper", "occupied"} - where.keys():
        raise SystemExit(f"these columns are missing: {sorted(missing)}. The file has {head}")
    day, found, bad = None, [], False
    for row in rows:
        today = row[0].split()[0]
        if today != day:
            if found:
                yield day, air_unit.steps(found, minutes), bad
            day, found = today, []
        x = {k: _value(k, row[i]) for k, i in where.items()}
        bad = x.pop("truth", 0) == 1
        heat, cool = x.pop("set_heat", None), x.pop("set_cool", None)
        if "supply_set" not in x and heat is not None and cool is not None:
            x["supply_set"] = heat if x["heating"] > x["cooling"] else cool
        found.append((float(len(found)), x))
    if found:
        yield day, air_unit.steps(found, minutes), bad


def _value(name: str, text: str) -> float | None:
    if text in ("", "NA", "#VALUE!"):
        return None
    return (float(text) - 32) / 1.8 if name in WARM else float(text)


def judge(day: list[air_unit.Step], design: AirUnitDesign, policy: Policy) -> dict | None:
    """What the app says about one day. None when the unit never ran steadily for long enough."""
    r = policy.air_unit
    if not air_unit.judged(day, r):
        return None
    signs = [b.sign for b in air_unit.check(day, design, r)]
    first = rank(policy.causes.faults["air_unit_wrong"], [Finding(by="air", sign=s, text="") for s in signs], {}, policy.causes.findings)
    plain = any(air_unit._held(s, lambda i, s=s: "supply_set" in s[i] and abs(s[i]["supply"] - s[i]["supply_set"]) > 2, r)
                for s in air_unit._running(day, r))
    return {"signs": signs, "cause": first.causes[0].cause if signs else None, "verdict": first.verdict if signs else None, "plain": plain}


def commissioned(good: list[list[air_unit.Step]], design: AirUnitDesign, policy: Policy) -> AirUnitDesign:
    """The unit with what was usual on its first good days filled in, as an engineer would do when it is connected."""
    learned = air_unit.learn(good, design, policy.air_unit)
    print("learned from", len(good), "good days:", learned)
    return design.model_copy(update=learned)


def cases(which: str, policy: Policy) -> Iterator[dict]:
    minutes = policy.air_unit.step_min
    if which == "new":
        with zipfile.ZipFile(NEW) as z:
            healthy = next(n for n in z.namelist() if Path(n).name == "AHU_annual.csv")
            with z.open(healthy) as f:
                good = [found for _, (_, found, _) in zip(range(LEARN_DAYS), _read(io.TextIOWrapper(f, encoding="utf-8-sig"), SHORT, minutes))]
            design = commissioned(good, NEW_UNIT, policy)
            seen: set[int] = set()
            for name in sorted(n for n in z.namelist() if n.endswith(".csv")):
                if z.getinfo(name).CRC in seen:          # the published set has four copies of one leak and of one outdoor sensor fault
                    continue
                seen.add(z.getinfo(name).CRC)
                part = next((p for k, p in {"coi_bias": "supply_sensor", "coi_": "cooling_valve", "damper": "damper", "oa_bias": "outdoor_sensor", "sa_bias": "supply_sensor"}.items()      # the document calls coi_bias sa_bias
                             if Path(name).name.lower().startswith(k)), None)
                with z.open(name) as f:
                    for n, (day, found, _) in enumerate(_read(io.TextIOWrapper(f, encoding="utf-8-sig"), SHORT, minutes)):
                        if name != healthy or n >= LEARN_DAYS:           # never judge a day that was learned from
                            yield {"unit": "SDAHU", "case": Path(name).stem, "day": day, "truth": part, "said": judge(found, design, policy)}
        return
    for name, (design, truth) in SETS[which].items():
        with open(SMALL / f"{name}.csv", encoding="utf-8-sig", newline="") as f:
            days = list(_read(f, NAMES, minutes))
            learned = [day for day, _, bad in days if not bad][:LEARN_DEV.get(name, 0)]
            if learned:
                design = commissioned([found for day, found, _ in days if day in learned], design, policy)
            for day, found, bad in days:
                if (name, day) in UNCLEAR or day in learned:
                    continue
                part = (truth.get(day) or "outdoor_sensor") if bad else None
                if not bad and day in truth:
                    raise SystemExit(f"{name} {day}: the label and the document do not agree")
                yield {"unit": name, "case": part or "healthy", "day": day, "truth": part, "said": judge(found, design, policy)}


def score(rows: list[dict]) -> dict:
    judged = [r for r in rows if r["said"]]
    out = {"days": len(rows), "not_judged": len(rows) - len(judged)}
    for name, found in (("app", lambda r: bool(r["said"]["signs"])), ("before", lambda r: r["said"]["plain"])):
        tp = sum(found(r) for r in judged if r["truth"])
        fn = sum(not found(r) for r in judged if r["truth"])
        fp = sum(found(r) for r in judged if not r["truth"])
        ok = sum(not found(r) for r in judged if not r["truth"])
        out[name] = {"faulty_found": tp, "faulty_missed": fn, "healthy_alarmed": fp, "healthy_quiet": ok,
                     "precision": _share(tp, tp + fp), "recall": _share(tp, tp + fn), "f1": _share(2 * tp, 2 * tp + fp + fn),
                     "false_alarm_rate": _share(fp, fp + ok)}
    hits = [r for r in judged if r["truth"] and r["said"]["signs"]]
    out["part_right"] = {"right": sum(r["said"]["cause"] == r["truth"] for r in hits), "of": len(hits)}
    return out


def _share(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("set", choices=["dev", "lab", "new"])
    p.add_argument("--publish", action="store_true", help=f"add the result to {OUT}")
    p.add_argument("--days", action="store_true", help="print every day")
    args = p.parse_args()
    rows = list(cases(args.set, load_policy()))
    by = defaultdict(list)
    for r in rows:
        by[r["unit"], r["case"]].append(r)
        if args.days:
            print(r["unit"], r["day"], r["truth"], r["said"])
    result = {"date": date.today().isoformat(), **score(rows), "cases": {}}
    for (unit, case), found in by.items():
        judged = [r["said"] for r in found if r["said"]]
        said = defaultdict(int)
        for s in judged:
            said[s["cause"] or "nothing"] += 1
        result["cases"][f"{unit} {case}"] = {"days": len(judged), "alarmed": sum(bool(s["signs"]) for s in judged),
                                             "alarmed_before": sum(s["plain"] for s in judged), "said": dict(said),
                                             "first_alarm_after_days": next((n for n, s in enumerate(judged, 1) if s["signs"]), None)}
    print(json.dumps(result, indent=1))
    if args.publish and args.set != "dev":
        old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
        result |= {k: v for k, v in old.get(args.set, {}).items() if k in ("rules", "with_copies")}
        OUT.write_text(json.dumps(old | {args.set: result}, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
