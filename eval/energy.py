"""Does the app forecast electricity well, and does it notice waste? python -m eval.energy read|fit|dev|new [--publish]

The data are the smart meters of 5,567 homes in London, 2011 to 2014, a reading each half hour (UK Power Networks, Low Carbon
London, CC BY 4.0, https://data.london.gov.uk/dataset/smartmeter-energy-use-data-in-london-households). None of it is ours.
  dev    the homes in parts 1 to 40. The method was made with these, so their score is not a result.
  new    the homes in parts 101 to 130. First opened when the method was finished.
  read   (then dev or new) turns the parts of one split into hourly values, once. fit   works out the weights on dev.
A "building" is the sum of 25 homes. That is our own grouping, and those homes do not share a real building.
Waste is added by software: a constant extra use, as from something that is left on. Nobody labelled real waste in these homes.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import zipfile
from datetime import date, datetime
from pathlib import Path

import numpy as np

from copilot.quality import energy

ZIP, CACHE = Path("data/research/london/parts.zip"), Path("data/research/london")
OUT = Path("results/energy.json")
PARTS = {"dev": range(1, 41), "new": range(101, 131)}
FIRST = datetime(2011, 11, 21)                    # a Monday
HOURS = 7 * 24 * 119                              # to 2014-03-03
GROUP = 25


def read(split: str) -> None:
    """Hourly kWh for each home, NaN where one of the two half hours is missing. Homes with time-of-use prices are left out."""
    homes: dict[str, np.ndarray] = {}
    with zipfile.ZipFile(ZIP) as z:
        names = {int(re.search(r"_(\d+)\.csv$", n).group(1)): n for n in z.namelist() if n.endswith(".csv")}
        for part in PARTS[split]:
            days: dict[str, int] = {}
            for line in io.TextIOWrapper(z.open(names[part]), encoding="utf-8"):
                home, tariff, when, kwh = line.split(",")
                if tariff != "Std" or when[14:19] not in ("00:00", "30:00"):
                    continue
                try:
                    value = float(kwh)
                except ValueError:
                    continue                      # "Null"
                day = days.get(when[:10])
                if day is None:
                    day = days[when[:10]] = (date.fromisoformat(when[:10]) - FIRST.date()).days
                # A reading is for the half hour that ends at its time.
                n = day * 48 + int(when[11:13]) * 2 + (when[14] == "3") - 1
                if 0 <= n < 2 * HOURS:
                    homes.setdefault(home, np.full(2 * HOURS, np.nan, "f4"))[n] = value
            print(part, len(homes), flush=True)
    if split == "new":                            # a home whose readings are cut between two parts must not be in both splits
        homes = {k: v for k, v in homes.items() if k not in set(np.load(CACHE / "dev.npz")["names"])}
    np.savez_compressed(CACHE / f"{split}.npz", names=np.array(sorted(homes)),
                        hours=np.array([homes[k][0::2] + homes[k][1::2] for k in sorted(homes)], "f4"))


def load(split: str) -> np.ndarray:
    return np.load(CACHE / f"{split}.npz")["hours"].astype(float)


def buildings(homes: np.ndarray, seed: int) -> np.ndarray:
    """Sums of 25 homes picked by chance. A home with a gap counts with its share of the others' use, if 9 in 10 are there."""
    order, out = np.random.default_rng(seed).permutation(len(homes)), []
    for k in range(len(homes) // GROUP):
        g = homes[order[k * GROUP:(k + 1) * GROUP]]
        there, level = np.isfinite(g), np.nanmean(g, 1, keepdims=True)
        share = np.nansum(g / level, 0) / np.maximum(there.sum(0), 1)
        out.append(np.where(there.mean(0) >= 0.9, share * level.sum(), np.nan))
    return np.array(out)


def cases(hours: np.ndarray):
    """A forecast every 31 hours, so that it starts at every hour and on every day. From July 2012 on."""
    for t in range(30 * 168, HOURS - 24, 31):
        past, then = hours[:, t - energy.BACK:t], hours[:, t:t + 24]
        ok = (np.isfinite(past).sum(1) >= 14 * 24) & np.isfinite(then).all(1) & (np.nansum(past, 1) > 0.02 * energy.BACK)
        if ok.any():
            yield t % 168, np.flatnonzero(ok), past[ok], then[ok]


def _weights(sets: list[np.ndarray]) -> list[float]:
    a = b = 0
    for hours in sets:
        for start, _, past, then in cases(hours):
            x, level = energy.features(past, start)
            x, y = x.reshape(-1, x.shape[2]), np.minimum((then / level[:, None]).ravel(), 20)
            a, b = a + x.T @ x, b + x.T @ y
    return [round(float(w), 4) for w in np.linalg.solve(a + 1e-4 * a[0, 0] * np.eye(len(a)), b)]


def fit() -> None:
    homes, out = load("dev"), {}
    for kind, sets in {"home": [homes], "building": [buildings(homes, k) for k in range(6)]}.items():
        w = np.array(_weights(sets))
        off = []
        for hours in sets:
            for start, _, past, then in cases(hours):
                x, level = energy.features(past, start)
                off.append(abs((np.maximum(0, x @ w) * level[:, None]).sum(1) - then.sum(1)) / (24 * level) / (0.03 + energy.spread(past)))
        c = float(np.quantile(np.concatenate(off), 0.8))
        out[kind] = {"weights": w.tolist(), "wide": [round(0.03 * c, 4), round(c, 4)]}
    path = Path(energy.__file__).with_name("energy.json")
    path.write_text(json.dumps({"inputs": energy.NAMES, "fitted_on": "homes in parts 1 to 40", **out}, indent=1) + "\n", encoding="utf-8")


SIMPLE = {"same_as_last_week": 7, "same_as_yesterday": 1, "usual_hour_of_4_weeks": 11}         # columns of energy.features


def forecasts(hours: np.ndarray, kind: str) -> dict:
    """Error of the hourly values (root mean square, as a share of the average use) and of the day's total. The middle meter counts."""
    n = len(hours)
    wrong = {k: np.zeros((n, 2)) for k in ("app", *SIMPLE)}
    used, times, inside, rows = np.zeros(n), np.zeros(n), 0, 0
    w = energy.weights()[kind]
    for start, who, past, then in cases(hours):
        x, level = energy.features(past, start)
        said = {k: x[..., c] * level[:, None] for k, c in SIMPLE.items()} | {"app": energy.predict(past, start, kind)}
        for k, v in said.items():
            wrong[k][who, 0] += ((v - then) ** 2).sum(1)
            wrong[k][who, 1] += abs(v.sum(1) - then.sum(1))
        wide = level * 24 * (w["wide"][0] + w["wide"][1] * energy.spread(past))
        inside += int((abs(said["app"].sum(1) - then.sum(1)) <= wide).sum())
        rows += len(who)
        used[who] += then.sum(1)
        times[who] += 1
    many = times >= 50
    hourly = {k: float(np.median(np.sqrt(v[many, 0] / times[many] / 24) / (used[many] / times[many] / 24))) for k, v in wrong.items()}
    day = {k: float(np.median(v[many, 1] / used[many])) for k, v in wrong.items()}
    better = {k: round(1 - hourly["app"] / hourly[k], 3) for k in SIMPLE}
    app_better = np.sqrt(wrong["app"][many, 0]) < np.sqrt(wrong["same_as_last_week"][many, 0])
    return {"meters": int(many.sum()), "forecasts": rows, "hourly_error": {k: round(v, 3) for k, v in hourly.items()},
            "day_total_error": {k: round(v, 3) for k, v in day.items()}, "better_than": better,
            "meters_better_than_last_week": round(float(app_better.mean()), 3), "day_total_in_range": round(inside / rows, 3)}


def _plain(days: np.ndarray) -> np.ndarray:
    """The alarm that is easy to make: each of the last 3 days over 1.5 times the middle of the 21 days before."""
    out = np.zeros(len(days), bool)
    for t in range(24, len(days) + 1):
        before, now = days[t - 24:t - 3], days[t - 3:t]
        if np.isfinite(now).all() and np.isfinite(before).sum() >= 14:
            out[t - 1] = now.min() > 1.5 * np.nanmedian(before)
    return out


def _app(days: np.ndarray) -> np.ndarray:
    least = [energy.always_on(d) for d in days]
    return np.array([energy.stays_on(least[max(0, t - 24):t]) is not None for t in range(1, len(least) + 1)])


def waste(hours: np.ndarray, watts=(50, 100, 200)) -> dict:
    """Extra use added from a day picked by chance. Found: an alarm within 10 days. An alarm without it may be real, nobody knows."""
    r, out = np.random.default_rng(7), {}
    by_day = hours.reshape(len(hours), -1, 24)
    alarms = {"app": lambda d: _app(d), "plain_alarm": lambda d: _plain(d.mean(1))}
    start = r.integers(400, 600, len(hours))
    for name, alarm in alarms.items():
        began, watched, found = 0, 0, {w: [] for w in watts}
        for days, t in zip(by_day, start):
            quiet = alarm(days)
            began += int((quiet[1:] & ~quiet[:-1]).sum())
            watched += int(np.isfinite(days).all(1).sum())
            if not np.isfinite(days[t - 24:t + 10]).all() or quiet[t - 7:t + 10].any():
                continue
            for w in watts:
                more = days[t - 24:t + 10].copy()
                more[24:] += w / 1000
                hit = np.flatnonzero(alarm(more)[24:])
                found[w].append(int(hit[0]) + 1 if len(hit) else 0)
        out[name] = {"alarms_per_home_and_year_with_nothing_added": round(began / watched * 365, 2), "homes": len(found[watts[0]]),
                     "found": {f"{w} W": round(float(np.mean([x > 0 for x in v])), 3) for w, v in found.items()},
                     "after_days": {f"{w} W": float(np.median([x for x in v if x])) if any(v) else None for w, v in found.items()}}
    return out


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m eval.energy")
    p.add_argument("what", choices=["read", "fit", "dev", "new"])
    p.add_argument("split", nargs="?", choices=list(PARTS))
    p.add_argument("--publish", action="store_true")
    a = p.parse_args()
    if a.what == "read":
        return read(a.split)
    if a.what == "fit":
        return fit()
    homes = load(a.what)
    result = {"date": date.today().isoformat(), "homes_in_split": len(homes), "forecast_home": forecasts(homes, "home"),
              "forecast_building": forecasts(buildings(homes, 100), "building"), "waste": waste(homes)}
    print(json.dumps(result, indent=1))
    if a.publish and a.what == "new":
        OUT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
