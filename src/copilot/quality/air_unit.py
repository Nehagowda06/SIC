"""Does a central air unit behave as physics and its own control say it should? Pure functions, no I/O.

Built on the AHU Performance Assessment Rules of NIST (House, Vaezi-Nejad and Whitcomb; listed in NISTIR 6964 and 7365):
the air in front of and behind each coil, and the mix of outdoor and return air, must fit the valves and dampers. Each rule
that is broken for long enough gives a sign. What a sign says about the cause is in config/causes.yaml.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from statistics import median, pstdev

from copilot.contracts import AirUnitDesign, AirUnitRules, Normal, Share

OPENINGS = 0.1                     # shares are learned for openings this far apart
Step = dict[str, float]            # averages over one step. "at" is the minute it began, the other keys are Points


@dataclass(frozen=True)
class Broken:
    sign: str
    since: float                   # minute
    until: float
    seen: dict[str, float]         # averages over that time, for the words of the finding


def steps(rows: Iterable[tuple[float, dict[str, float | None]]], minutes: int) -> list[Step]:
    """Averages for each stretch of `minutes`. A point that was never read in a stretch is missing from it."""
    sums: dict[int, dict[str, list[float]]] = {}
    for at, values in rows:
        box = sums.setdefault(int(at // minutes), {})
        for name, v in values.items():
            if v is not None:
                s = box.setdefault(name, [0.0, 0])
                s[0] += v
                s[1] += 1
    return [{"at": n * minutes, **{k: s / c for k, (s, c) in box.items()}} for n, box in sorted(sums.items())]


def _mode(x: Step, r: AirUnitRules) -> str:
    if x.get("heating", 0) > r.valve:
        return "heating"
    if x["cooling"] <= r.valve:
        return "coils off"
    return "cooling"


def _helps(x: Step, d: AirUnitDesign, margin: float) -> bool | None:
    """Should outdoor air be used for cooling now? None close to the limit, or when it is not known."""
    if "outdoor" not in x:
        return None
    limit = d.free_cooling_below_c
    if d.free_cooling_below_return_c is not None and "return" in x:
        limit = x["return"] - d.free_cooling_below_return_c
    if limit is None or abs(x["outdoor"] - limit) <= margin or abs(x["outdoor"] - d.free_cooling_above_c) <= margin:
        return None
    return d.free_cooling_above_c < x["outdoor"] < limit


def _coil(x: Step, d: AirUnitDesign) -> float:
    """What the coils did to the air, without what the fan and the place of the sensors always do."""
    return x["supply"] - x["mixed"] - (d.coils_off.usual_c if d.coils_off else d.fan_heat_c)


def _signs(x: Step, d: AirUnitDesign, r: AirUnitRules) -> set[str]:
    """Every rule that this one step breaks."""
    t, shut, full, mode = r.temperature_c, r.valve, 1 - r.valve, _mode(x, r)
    out = set()
    coil = _coil(x, d)
    cooling, heating = x["cooling"], x.get("heating", 0.0)
    if mode == "coils off":
        near = d.coils_off.within_c if d.coils_off else t
        out |= {"heats_alone"} if coil > near else {"cools_alone"} if coil < -near else set()
    if mode == "cooling" and coil > t:
        out.add("warmer_while_cooling")
    if mode == "heating" and coil < -t:
        out.add("colder_while_heating")
    if mode == "cooling" and cooling >= r.works_from and coil > -r.works_c:
        out.add("no_cooling")
    if mode == "heating" and heating >= r.works_from and cooling <= shut and -t <= coil < r.works_c:
        out.add("no_heat")
    if heating > shut and cooling > shut:
        out.add("heats_and_cools")
    if "supply_set" in x:
        off = x["supply"] - x["supply_set"]
        if cooling >= full and off > t:
            out.add("cooling_not_enough")
        if heating >= full and off < -t:
            out.add("heating_not_enough")
    if {"outdoor", "return", "damper"} <= x.keys():
        out |= _mix(x, d, r)
    return out


def _mix(x: Step, d: AirUnitDesign, r: AirUnitRules) -> set[str]:
    t, out = r.temperature_c, set()
    outdoor, back = x["outdoor"], x["return"]
    apart = abs(outdoor - back)
    if x["damper"] >= 1 - r.valve and apart >= r.apart_c:
        usual, near = (d.full_open.usual_c, d.full_open.within_c) if d.full_open else (0.0, t)
        gap = (x["mixed"] - outdoor - usual) * (1 if back > outdoor else -1)      # above 0: towards the return air
        if gap < -near:
            out.add("mix_impossible")
        elif gap > near:
            out.add("too_little_outdoor_air" if gap / apart > r.air_share else "outdoor_a_little_off")
    elif x["mixed"] < min(outdoor, back) - t or x["mixed"] > max(outdoor, back) + t:
        out.add("mix_impossible")
    elif apart >= r.apart_c:
        share = (x["mixed"] - back) / (outdoor - back)
        learned = next((s for s in d.shares if abs(s.opening - x["damper"]) <= OPENINGS / 2), None)
        if learned and learned.within < abs(share - learned.usual) <= r.air_share:
            out.add("share_a_little_off")
        elif learned and abs(share - learned.usual) > r.air_share:
            out.add("too_little_outdoor_air" if share < learned.usual else "too_much_outdoor_air")
        elif learned:
            pass
        elif share < x["damper"] - r.air_share:
            out.add("too_little_outdoor_air")
        elif x["damper"] <= d.damper_min + r.valve and share > x["damper"] + r.air_share:
            out.add("too_much_outdoor_air")
    # Not by the limit in the unit's papers: real units in our test did not keep to it.
    if outdoor > back + t and x["cooling"] > r.valve and x["damper"] > d.damper_min + 0.1:
        out.add("damper_open_in_vain")
    if _helps(x, d, t) and x["damper"] <= d.damper_min + r.valve and x["cooling"] > r.valve:
        out.add("damper_not_used")
    return out


def _running(found: list[Step], r: AirUnitRules) -> list[list[Step]]:
    """The stretches in which the unit ran steadily, without the time after each start or change."""
    out: list[list[Step]] = []
    before, started, changed = None, None, None
    for x in found:
        if not {"supply", "mixed", "cooling", "fan"} <= x.keys() or x["fan"] < 0.5 or x.get("occupied", 1) < 0.5:
            before = None
            continue
        if before is None or x["at"] - before["at"] > r.step_min:
            started, changed = x["at"], None
            out.append([])
        elif _mode(x, r) != _mode(before, r):
            changed = x["at"]
            out.append([])
        before = x
        if x["at"] - started >= r.settle_min and (changed is None or x["at"] - changed >= r.change_min):
            out[-1].append(x)
    return [s for s in out if s]


def _held(stretch: list[Step], test: Callable[[int], bool], r: AirUnitRules) -> list[Step]:
    """The longest time without a break in which the test is true, if it is long enough."""
    best, now = [], []
    for i, x in enumerate(stretch):
        now = [*now, x] if test(i) else []
        best = max(best, now, key=len)
    return best if len(best) * r.step_min >= r.hold_min else []


def judged(found: list[Step], r: AirUnitRules) -> bool:
    """Did the unit run steadily for long enough that a rule could have been broken?"""
    return any(len(s) * r.step_min >= r.hold_min for s in _running(found, r))


def check(found: list[Step], d: AirUnitDesign, r: AirUnitRules) -> list[Broken]:
    """All signs in this time, the longest first. An empty list means that no rule was broken, not that the unit is fine."""
    longest: dict[str, list[Step]] = {}
    for stretch in _running(found, r):
        signs = [_signs(x, d, r) for x in stretch]
        for sign in set().union(*signs):
            held = _held(stretch, lambda i, s=sign: s in signs[i], r)
            if len(held) > len(longest.get(sign, [])):
                longest[sign] = held
    held = longest.get("cools_alone") or longest.get("heats_alone")
    if held:
        if pstdev([_coil(x, d) for x in held]) <= r.learned_margin_c / 2:
            longest["same_amount"] = held
        if "heating" not in held[0] and "heats_alone" in longest:
            longest["no_heating_coil"] = held
    return sorted((Broken(sign, h[0]["at"], h[-1]["at"] + r.step_min,
                          {k: sum(x[k] for x in h if k in x) / n for k in h[0] if (n := sum(k in x for x in h))})
                   for sign, h in longest.items()), key=lambda b: (b.since - b.until, b.sign))


def learn(good: Iterable[list[Step]], d: AirUnitDesign, r: AirUnitRules) -> dict[str, Normal | list[Share]]:
    """What is usual for this unit, from days on which it was known to be fine. The result belongs in the inventory file."""
    seen: dict[str, list[float]] = {"coils_off": [], "full_open": []}
    shares: dict[int, list[float]] = {}
    for day in good:
        for x in (x for stretch in _running(day, r) for x in stretch):
            if _mode(x, r) == "coils off":
                seen["coils_off"].append(x["supply"] - x["mixed"])
            if not {"outdoor", "return", "damper"} <= x.keys() or abs(x["outdoor"] - x["return"]) < r.apart_c:
                continue
            if x["damper"] >= 1 - r.valve:
                seen["full_open"].append(x["mixed"] - x["outdoor"])
            else:
                shares.setdefault(round(x["damper"] / OPENINGS), []).append((x["mixed"] - x["return"]) / (x["outdoor"] - x["return"]))
    enough = 5 * r.hold_min / r.step_min                      # five hours, or it says too little
    out: dict = {}
    for name, values in seen.items():
        if len(values) >= enough:
            usual, strayed = _usual(values)
            out[name] = Normal(usual_c=round(usual, 2), within_c=round(strayed + r.learned_margin_c, 2))
    rows = [(n * OPENINGS, *_usual(values)) for n, values in sorted(shares.items()) if len(values) >= enough]
    out["shares"] = [Share(opening=round(o, 2), usual=round(u, 3), within=round(s + r.learned_margin_share, 3)) for o, u, s in rows]
    return out


def _usual(values: list[float]) -> tuple[float, float]:
    """The middle, and how far all but one in a hundred stayed from it."""
    usual = median(values)
    return usual, sorted(abs(v - usual) for v in values)[int(0.99 * (len(values) - 1))]


__all__ = ["Broken", "Step", "check", "judged", "learn", "steps"]
