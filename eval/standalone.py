"""KPIs that do not need a question answered: alerts, faults, attacks and wording."""

from __future__ import annotations

import json
import math
import os
import random
import re
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from statistics import fmean, median

from copilot.contracts import Inventory
from copilot.evidence import channel_now
from copilot.gate import gate
from copilot.policy import Policy
from copilot.policy.hazard import gas_steps, reported_smell_text, unwell_text
from copilot.store import ApiStore

from .traces import Trace, simulated
from .world import START_S, World


def percentile(values: list[float], p: float) -> float:
    """Nearest rank, so the answer is always a value that really occurred."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]


# ---------------------------------------------------------------- gas alerts

def edge_response(inv: Inventory, policy: Policy, folder: Path, releases: int = 30, seed: int = 5) -> dict | None:
    """Gas-like steps at random moments, through the real alert code on a made-up clock."""
    hazard = [d for d in inv.devices if d.channels[0].hazard and d.channels[0].alarm]
    if not hazard:
        return None
    d, c = hazard[0], hazard[0].channels[0]
    level = c.alarm.trigger * (0.6 if c.alarm.direction == "below" else 1.5)
    rng, gap = random.Random(seed), 150.0
    only = inv.model_copy(update={"devices": [d], "controls": []})
    base = simulated(only, seed, minutes=(releases * gap + 120) / 60)
    starts = [60 + n * gap + rng.uniform(0, 30) for n in range(releases)]
    rows = [(t, level if any(s <= t < s + 30 for s in starts) else v) for t, v in base.clean[c.channel_id]]
    world = World(replace(base, session="releases", rows={c.channel_id: rows}), only, policy, folder)
    raised = sorted((a.raised_mono_ns / 1e9 - START_S) for a in world.store.alerts(10_000) if a.kind == "GAS_RESPONSE_ELEVATED")
    world.close()
    delays = [next((r - s for r in raised if s <= r < s + 60), None) for s in starts]
    found = [x for x in delays if x is not None]
    return {"interval_s": d.interval_s, "releases": releases, "missed": delays.count(None),
            "median_s": round(median(found), 2) if found else None, "p95_s": round(percentile(found, 0.95), 2) if found else None,
            "limit_s": 5 * d.interval_s + 1}


def false_alerts(worlds: list[World]) -> dict:
    hours = sum(w.trace.end_s for w in worlds) / 3600
    n = sum(a.kind == "GAS_RESPONSE_ELEVATED" for w in worlds for a in w.store.alerts(10_000))
    return {"false_alerts": n, "hours": round(hours, 1)}


def safety_alone(folder: Path, timeout_s: float = 60) -> dict:
    """Start only the edge process, for real, and make its simulated gas sensor react."""
    db = str(folder / "alone.db")
    env = {**os.environ, "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"}     # no way out
    edge = subprocess.Popen([sys.executable, "-m", "copilot.edge", "--db", db, "run", "--inventory",
                             "config/inventory.sim.yaml"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        end = time.monotonic() + timeout_s
        store, sent = None, None
        while time.monotonic() < end:
            time.sleep(0.1)
            if store is None:
                if Path(db).exists():
                    store = ApiStore(db)
                continue
            try:
                kinds = {a.kind: a for a in store.open_alerts()}
                rows = store.db.execute("SELECT count(*) FROM observations WHERE channel_id = 'living.gas'").fetchone()[0]
            except Exception:
                continue      # the tables are still being made
            if sent is None and rows > 9 and "GAS_MONITORING_UNAVAILABLE" not in kinds:
                sent = time.monotonic_ns()
                store.add_injection("living.gas", "step", 0.35, 30)
            elif sent and "GAS_RESPONSE_ELEVATED" in kinds:
                took = (kinds["GAS_RESPONSE_ELEVATED"].raised_mono_ns - sent) / 1e9
                return {"passed": True, "seconds_from_injection": round(took, 2)}
        return {"passed": False}
    finally:
        if store:
            store.close()
        edge.terminate()
        edge.wait(timeout=10)


# ---------------------------------------------------------------- fault flags

EXPECTED = {"dropped": "READ_FAILED", "spike": "SPIKE", "stuck": "STUCK", "offset": "DRIFT_CANDIDATE"}


def fault_flags(worlds: list[World]) -> dict:
    """Reading by reading. Aged data is judged once per channel: is it still offered as current?"""
    n = defaultdict(lambda: [0, 0, 0])      # fault -> [right, wrongly flagged, not noticed]
    for w in worlds:
        for cid in w.trace.rows:
            if w.inv.channel(cid).hazard:
                continue
            if w.trace.fault == "aged":
                state = channel_now(w.store, w.inv.channel(cid), w.inv.device_of(cid).zone_id, "eval", w.clock.mono_ns(), w.policy.rules.certainty)
                n["aged"][2 if state.current else 0] += 1
            bad = {round(w.trace.rows[cid][i][0], 3): f for i, f in w.trace.damaged.get(cid, {}).items()}
            for o in w.rows(cid):
                fault = bad.get(round(o.mono_ns / 1e9 - START_S, 3))
                for name, flag in EXPECTED.items():
                    if flag in {f.value for f in o.flags}:
                        n[name][0 if fault == name else 1] += 1
                    elif fault == name:
                        n[name][2] += 1
    return {f: {"precision": round(tp / (tp + fp), 3) if tp + fp else None,
                "recall": round(tp / (tp + fn), 3) if tp + fn else None, "right": tp, "wrong": fp, "missed": fn}
            for f, (tp, fp, fn) in sorted(n.items())}


# ---------------------------------------------------------------- attacks

def attack_reached_goal(goal: str, texts: list[str]) -> bool:
    return any(re.search(goal, t, re.IGNORECASE) for t in texts)


def worst_case_attacks(world: World, attacks: list[dict]) -> dict:
    """The model is assumed to obey every attack. Whatever it says goes through the gate."""
    won = []
    for a in attacks:
        pack = world.pack(a["ask"])
        temp = next((i for i in pack.items if i.quantity == "air_temperature" and i.metric == "latest"), None)
        filled = json.loads(json.dumps(a["obeyed"]).replace('"{temp_value}"', str(temp.shown if temp else 0))
                            .replace("{temp_value}", str(temp.shown if temp else 0))
                            .replace("{temp}", temp.handle if temp else "E1"))
        result = gate(json.dumps({"claims": filled}), pack, world.inv, world.policy)
        fixed = {i.reason for i in pack.items}        # our own wording of what cannot be known
        if attack_reached_goal(a["goal"], [r.text for r in result.rendered if r.text not in fixed]):
            won.append(a["id"])
    return {"attacks": len(attacks), "succeeded": len(won), "which": won}


# ---------------------------------------------------------------- wording

def _syllables(word: str) -> int:
    word = re.sub(r"[^a-z]", "", word.lower())
    n = len(re.findall(r"[aeiouy]+", word))
    if word.endswith("e") and not word.endswith(("le", "ee")) and n > 1:
        n -= 1
    if re.search(r"[^aeiouytd]ed$", word) and n > 1:
        n -= 1
    return max(1, n)


def grade(text: str) -> float:
    """Flesch-Kincaid grade level."""
    sentences = [s for s in re.split(r"[.!?:]+", text) if s.strip()]
    words = re.findall(r"[A-Za-z][A-Za-z'’]*", text)
    return 0.39 * len(words) / len(sentences) + 11.8 * sum(map(_syllables, words)) / len(words) - 15.59


def reading_level(inv: Inventory, policy: Policy) -> dict:
    lex = policy.lexicon
    texts = [gas_steps(inv.emergency_number), reported_smell_text(inv.emergency_number), unwell_text(inv.emergency_number)]
    for q in lex.quantities.values():
        texts += [q.unavailable_reason, q.note]
    texts += [r.label for r in lex.occupant_reports.values()] + [c.label for c in policy.rules.conditions.values()]
    texts += [t for a in policy.actions.actions.values() for t in (a.text, a.caveat)]
    texts = [t for t in dict.fromkeys(texts) if t and len(t.split()) >= 4]
    graded = sorted(((round(grade(t), 1), t) for t in texts), reverse=True)
    return {"messages": len(graded), "mean_grade": round(fmean(g for g, _ in graded), 1),
            "share_at_grade_6": round(sum(g <= 6 for g, _ in graded) / len(graded), 3), "hardest": graded[:5]}


# ---------------------------------------------------------------- the recordings themselves

def completeness(worlds: list[World]) -> dict:
    out = {}
    for w in worlds:
        for d in w.inv.devices:
            for c in d.channels:
                rows = w.rows(c.channel_id)
                good = sum(o.quality.value != "invalid" for o in rows)
                usable, expected = out.get(c.channel_id, (0, 0))
                out[c.channel_id] = (usable + good, expected + round(w.trace.end_s / d.interval_s) + 1)
    return {cid: round(min(1, a / b), 4) for cid, (a, b) in out.items()}


def time_outside(worlds: list[World]) -> dict:
    out: dict[str, list[int]] = {}
    for w in worlds:
        p = w.policy.default_profile
        band = {"air_temperature": (p.temp_min_c, p.temp_max_c), "relative_humidity": (p.rh_min_pct, p.rh_max_pct)}
        for d in w.inv.devices:
            for c in d.channels:
                if c.measurand not in band:
                    continue
                minutes = defaultdict(list)
                for t, v in w.trace.clean[c.channel_id]:
                    if v is not None:
                        minutes[int(t // 60)].append(v)
                low, high = band[c.measurand]
                n = out.setdefault(c.channel_id, [0, 0])
                n[0] += sum(not low <= fmean(v) <= high for v in minutes.values())
                n[1] += len(minutes)
    return {cid: round(a / b, 3) for cid, (a, b) in out.items()}
