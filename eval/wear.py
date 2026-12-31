"""Does the app warn before equipment fails? python -m eval.wear dev|new [--publish]   (example: writes the recording of the app)

The data are the air conditioners of an office building in Bangkok, every minute from July 2018 to December 2019 (CU-BEMS,
Chulalongkorn University, https://doi.org/10.6084/m9.figshare.11726517, CC BY 4.0 as recorded at VTechWorks). None of it is ours.
  dev    floors 1 to 3 (floor 1 has no thermometers). The method was made with these, so their score is not a result.
  new    floors 4 to 7. First opened when the method was finished. It has been seen now, so a new claim needs new data.
One room is one case: all its air conditioners together, and its thermometer.

The equipment in these data did not visibly wear out, and nobody noted a failure. So the wear is ADDED BY SOFTWARE: from some day
on, the room moves less and less in each run, until the equipment does nothing at the end. Real wear may look different.

Goals, written before `new` was opened:
  1. at least 80% of the rooms with 40 good starts can be judged
  2. at least 80% of the worn equipment is warned about before half of its strength is gone, where the thermometer gave at least
     6 good starts on the way there. The number without that condition is given too
  3. at most 0.5 warnings a year and room when nothing was added
Two simple ways are measured beside it: the alarm the app had before (the room moved less than 0.5 °C in 15 minutes), and one
single start that is a quarter weaker than usual.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path
from statistics import median

import numpy as np

from copilot.policy import load_policy
from copilot.quality.wear import Start, judge, measure

DATA, OUT = Path("data/research/wear"), Path("results/wear.json")
FLOORS = {"dev": (2, 3), "new": (4, 5, 6, 7)}
DAY = 1440
RAMPS = (60, 120, 240)             # days from the first loss to no effect at all
EVERY = 10                         # a new beginning of the wear every so many days
OLD_MIN, OLD_C = 15, 0.5
EXAMPLE = Path("config/recordings/starts-office.csv")


def load(split: str, floor: int) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    times, columns = [], defaultdict(list)
    for year in (2018, 2019):
        with open(DATA / split / f"{year}Floor{floor}.csv", encoding="utf-8", newline="") as f:
            rows = csv.reader(f)
            names = next(rows)
            keep = [i for i, n in enumerate(names) if i and ("AC" in n or "degC" in n)]
            minutes, values = [], []
            for r in rows:
                if len(r) < len(names):            # the published file of floor 6 ends in the middle of 22 October 2019
                    continue
                minutes.append(np.datetime64(r[0].replace(" ", "T"), "m"))
                values.append([float(r[i]) if r[i] else np.nan for i in keep])
        times.append(np.array(minutes))
        for i, column in zip(keep, np.array(values, "f4").T):
            columns[names[i]].append(column)
    return np.concatenate(times), {k: np.concatenate(v) for k, v in columns.items()}


def rooms(split: str):
    """(name, minute of each row, running or not, temperature). A minute without a power reading counts as not known (-1)."""
    for floor in FLOORS[split]:
        t, columns = load(split, floor)
        minute = (t - t[0]).astype(int)
        for zone in sorted({k.split("_")[0] for k in columns}):
            power = [v for k, v in columns.items() if k.startswith(f"{zone}_AC") and np.nanpercentile(v, 95) > 0.3]
            temp = columns.get(f"{zone}_S1(degC)")
            if temp is None or not power:
                continue
            total = np.sum(power, 0)
            full = np.full(minute[-1] + 1, np.nan, "f4"), np.full(minute[-1] + 1, np.nan, "f4")
            full[0][minute], full[1][minute] = total, temp
            on = np.where(np.isnan(full[0]), -1, (full[0] > 0.2 * np.nanpercentile(total, 97)).astype(int))
            yield f"floor {floor}, {zone}", on, full[1]


def starts(on: np.ndarray, temp: np.ndarray, rule) -> tuple[list[Start], list[float]]:
    """Good starts, and how far the room moved in the first 15 minutes of each."""
    out, early = [], []
    rest, run, around = int(rule.rest_min), int(rule.run_min), int(rule.around_min)
    for a in np.flatnonzero((on[1:] == 1) & (on[:-1] == 0)) + 1:
        if a < rest or a + run > len(on) or on[a - rest:a].any() or (on[a:a + run] != 1).any():
            continue
        good = lambda x: x[np.isfinite(x)].tolist()  # noqa: E731
        before = good(temp[a - around:a])
        if found := measure(before, good(temp[a + run - around:a + run])):
            soon = measure(before, good(temp[a + OLD_MIN - 2:a + OLD_MIN + 1]))
            out.append(Start(int(a) // DAY, *found))
            early.append(soon[1] if soon else float("nan"))
    return out, early


def rises(x: list[bool]) -> int:
    return sum(b and not a for a, b in zip([False, *x], x))


def test(split: str, rule) -> dict:
    result, per_room = {"rooms": 0, "with_enough_starts": 0, "judged": 0}, {}
    days = quiet = quiet_one = quiet_old = 0
    worn = defaultdict(list)
    for name, on, temp in rooms(split):
        result["rooms"] += 1
        found, early = starts(on, temp, rule)
        states = [judge(found[:n + 1], found[n].day, rule) for n in range(len(found))]
        first = next((n for n, w in enumerate(states) if w.state != "learning"), None)
        per_room[name] = {"good_starts": len(found)}
        if first is None:
            continue
        result["with_enough_starts"] += 1
        usual = states[first].usual_c
        per_room[name] |= {"usual_c": round(usual, 2), "judged": states[first].state != "unfit"}
        if states[first].state == "unfit":
            continue
        result["judged"] += 1
        watched = len({s.day for s in found[first + 1:]})
        false = rises([w.state == "weaker" for w in states])
        one = rises([s.moved_c < (1 - rule.weaker) * usual for s in found[first + 1:]])
        old = rises([e < OLD_C for e in early[first + 1:]])
        days, quiet, quiet_one, quiet_old = days + watched, quiet + false, quiet_one + one, quiet_old + old
        per_room[name] |= {"days_with_a_good_start": watched, "warnings": false}
        learned_day, last_day = found[first].day, found[-1].day
        for ramp in RAMPS:
            for begin in range(learned_day + 1, last_day - ramp + 1, EVERY):
                loss = lambda day, begin=begin, ramp=ramp: min(1.0, max(0.0, (day - begin) / ramp))  # noqa: E731
                tail = [n for n in range(first + 1, len(found)) if found[n].day >= begin]
                changed = [replace(s, moved_c=s.moved_c * (1 - loss(s.day))) if s.moved_c > 0 else s for s in found]
                # A warning that is there without any wear is no discovery.
                hit = next((loss(found[n].day) for n in tail if states[n].state != "weaker" and judge(changed[:n + 1], found[n].day, rule).state == "weaker"), 1.0)
                hit_old = next((loss(found[n].day) for n in tail if early[n] * (1 - loss(found[n].day)) < OLD_C), 1.0)
                on_the_way = sum(loss(found[n].day) < 0.5 for n in tail)
                worn[ramp].append((name, hit, hit_old, on_the_way >= rule.recent_starts))
    year = 365 / max(days, 1)
    result |= {"days_watched": days, "warnings_with_nothing_added": quiet, "warnings_a_year_and_room": round(quiet * year, 2),
               "one_start_warnings_a_year_and_room": round(quiet_one * year, 2), "old_alarm_a_year_and_room": round(quiet_old * year, 2), "worn": {}}
    for key, cases in [*((f"{r} days", worn[r]) for r in RAMPS), ("all", [c for r in RAMPS for c in worn[r]])]:
        seen = [c for c in cases if c[3]]
        result["worn"][key] = {
            "cases": len(cases), "with_readings": len(seen),
            "warned_before_half_lost": round(sum(c[1] < 0.5 for c in seen) / max(len(seen), 1), 3),
            "warned_before_half_lost_all_cases": round(sum(c[1] < 0.5 for c in cases) / max(len(cases), 1), 3),
            "middle_loss_at_warning": round(median(c[1] for c in seen), 2) if seen else None,
            "old_alarm_before_half_lost": round(sum(c[2] < 0.5 for c in seen) / max(len(seen), 1), 3),
            "old_alarm_middle_loss": round(median(c[2] for c in seen), 2) if seen else None}
    by_room = defaultdict(list)
    for name, hit, _, ok in worn["all"] or [c for r in RAMPS for c in worn[r]]:
        if ok:
            by_room[name].append(hit < 0.5)
    for name, hits in by_room.items():
        per_room[name]["warned_before_half_lost"] = round(sum(hits) / len(hits), 2)
    return result | {"by_room": per_room}


def example(rule) -> None:
    """The past of one office room for config/inventory.wear-studio.yaml, with wear that we add in its last 70 days."""
    found = next(starts(on, temp, rule)[0] for name, on, temp in rooms("dev") if name == "floor 3, z2")
    last = found[-1].day
    with open(EXAMPLE, "w", encoding="utf-8", newline="\n") as f:
        f.write("days_ago,start_c,moved_c\n")
        for s in found:
            f.write(f"{last - s.day},{s.start_c:.2f},{s.moved_c * (1 - max(0.0, (s.day - last + 70) / 140)):.2f}\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["dev", "new", "example"])
    p.add_argument("--publish", action="store_true")
    a = p.parse_args()
    settings = load_policy().rules.wear
    if a.what == "example":
        example(settings)
    else:
        r = test(a.what, settings)
        print(json.dumps(r, indent=1))
        if a.publish and a.what == "new":
            commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
            head = {"rules_frozen_in_commit": commit, "date": date.today().isoformat(), "wear": "added by software to real recordings"}
            OUT.write_text(json.dumps(head | r, indent=2) + "\n", encoding="utf-8", newline="\n")
