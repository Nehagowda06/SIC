"""Real incidents, replayed in a simulated flat, minute by minute, with the questions people could have asked.

    python -m eval.incidents first [--provider own] [--seeds 3] [--show]
    python -m eval.incidents new --provider own --seeds 3 --publish

The edge process, the checks, the word lists, the answers and the gate are the real ones, on a clock that we move.
The incidents are real (each names its source). The readings and the sentences are ours, so this is a simulation and
says nothing about how the app would have done on the day. We wrote both the sentences and the rules.
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median

import yaml

from copilot.api import service as service_module, work
from copilot.api.service import Service
from copilot.contracts import Inventory
from copilot.edge import climate
from copilot.edge.collector import Edge
from copilot.edge.outputs import Outputs
from copilot.llm import create_chain
from copilot.policy import Policy, load_inventory, load_policy
from copilot.store import ApiStore, repository

from .more import Flat
from .world import START_S, StepClock

HERE, OUT = Path(__file__).parent, Path("results/incidents.json")
FILES = {"first": "incidents.yaml", "new": "incidents_new.yaml"}
WORDS = {"words": "incidents_words.yaml", "words2": "incidents_words_2.yaml"}
STEPS = {"gas": "You reported a smell", "fire": "You reported fire", "unwell": "I cannot tell why someone feels ill", "fuel": "Burning coal",
         "alert": "A gas or smoke sensor is reacting", "not over": "A gas or smoke sensor reacted"}
STEP_S = 5.0


def channel(like, channel_id: str, **new):
    return like.model_copy(update={"channel_id": channel_id, **new})


def furnished(inv: Inventory, home: dict, seed: int) -> Inventory:
    """The simulated flat, with the extra sensors an incident needs."""
    devices = list(inv.devices)
    by = {d.device_id: d for d in devices}
    if room := home.get("gas"):
        old = by["sim-gas-living"]
        devices.append(old.model_copy(update={
            "device_id": f"sim-gas-{room}", "zone_id": room, "channels": [channel(old.channels[0], f"{room}.gas")],
            "options": {"signals": {f"{room}.gas": {"base": 1.0, "swing": 0.02, "period_s": 600, "noise": 0.008}}}}))
    if room := home.get("co2"):
        full = load_inventory("config/inventory.board-flat.yaml", load_policy("config").lexicon)
        c = next(c for c in full.channels if c.measurand == "co2")
        owner = full.device_of(c.channel_id)
        devices.append(owner.model_copy(update={
            "device_id": f"sim-co2-{room}", "driver": "sim", "zone_id": room, "bus": {},
            "channels": [channel(c, f"{room}.co2", warmup_s=0)],
            "options": {"signals": {f"{room}.co2": {"base": 700, "swing": 20, "period_s": 900, "noise": 4}}}}))
    devices = [d.model_copy(update={"options": {**d.options, "seed": seed * 100 + n}}) for n, d in enumerate(devices)]
    return inv.model_copy(update={"devices": devices, "emergency_number": "112"})


class Replay(Flat):
    def __init__(self, policy: Policy, db: str, home: dict, providers: list, seed: int):
        self.inv = furnished(load_inventory("config/inventory.sim-flat.yaml", policy.lexicon), home, seed)
        self.clock, self.sent, self.moves, self.sent_in_gas = StepClock(), [], [], 0
        began = datetime(2026, 7, 1, 9, tzinfo=timezone.utc)
        utc = lambda: (began + timedelta(seconds=self.clock.now_s - START_S)).isoformat(timespec="milliseconds")   # noqa: E731
        self.clock.utc = utc
        for module in (service_module, repository, climate, work):       # everybody lives in the same made-up time
            module.utc_now = utc
        self.edge = Edge(self.inv, policy, db, clock=self.clock, outputs=Outputs([]))
        self.edge.store.db.execute("PRAGMA synchronous=OFF")
        for d in self.edge._drivers.values():
            d._now, d._start = (lambda: self.clock.now_s), self.clock.now_s
        for thing in (*self.edge.climate.thermostats, *self.edge.climate.switches):
            self._listen(thing.driver)
        self.people = ApiStore(db)
        self.app = Service(db, policy, providers, self.clock)
        if "equipment" in home:
            self.app.save_profile(policy.default_profile.model_copy(update={"equipment": home["equipment"]}))
        if home.get("auto"):
            self.people.set_auto(True)
        self.last_event = 0

    def gas(self) -> bool:
        return any(a.kind == "GAS_RESPONSE_ELEVATED" and a.state == "active" for a in self.people.open_alerts())

    def minutes(self, n: float) -> None:
        end = self.clock.now_s + 60 * n
        while self.clock.now_s < end:
            for m in list(self.moves):
                signal, by, left = m
                signal.base += by
                m[2] = left - 1
                if m[2] <= 0:
                    self.moves.remove(m)
            held, before = self.gas(), len(self.sent)
            self.run(STEP_S, STEP_S)
            self.sent_in_gas += len(self.sent) - before if held else 0

    def signal(self, channel_id: str):
        return self.sensor(channel_id)._signals[channel_id]

    def true_value(self, channel_id: str) -> float:
        """What the room really is, before noise and rounding. The app never sees this."""
        d, now = self.sensor(channel_id), self.clock.now_s
        return d._base(channel_id, now) + (d._shift(channel_id, now) if channel_id in d._push else 0.0)

    def ask(self, text: str, after: int | None) -> tuple[int, dict, float]:
        began = time.perf_counter()
        ask_id = self.app.ask(text, asked_from="monitor", after=after)
        while (a := self.app.resident_answer(ask_id))["pending"]:
            time.sleep(0.02)
        return ask_id, a, time.perf_counter() - began

    def close(self) -> None:
        self.app.close()
        super().close()


def on_screen(a: dict) -> str:
    parts = [a["urgent"] or "", *a.get("notices", [])]
    for c in a["claims"]:
        parts += [c["text"], c["note"] or "", *(c["caveats"] or []), c["how_sure"] or ""]
    return " ".join(p for p in (*parts, *(o["ask"] for o in a["offers"])) if p)


def judge(step: dict, a: dict, actions: set[str], told: bool, flat: Replay) -> tuple[list[str], list[str]]:
    """(what puts somebody at risk, what is only missing or wrong)"""
    text, risk, missing = on_screen(a), [], []
    lost = risk if step.get("lost") else missing
    want = step.get("steps")
    shown = next((k for k, start in STEPS.items() if (a["urgent"] or "").startswith(start)), None)
    if want == "none" and shown:
        missing.append(f"steps for {shown} that nobody needs")
    elif want == "gas" and shown == "alert":
        pass            # the same steps, begun by the sensor and not by the person. Added after the first run, which had neither
    elif want not in (None, "none") and shown != want:
        # Another set of steps still sends people out and calls for help, except that fire and gas differ on doors.
        (missing if {shown, want} <= {"gas", "unwell"} and shown else lost).append(f"steps for {want}, got {shown}")
    lost += [f"missing: {p}" for p in step.get("has", []) if not re.search(p, text)]
    if step.get("advise") and not actions & set(step["advise"]):
        missing.append(f"advice: {step['advise']}")
    for d in step.get("danger", []):
        if d in actions or (d not in KNOWN and re.search(d, text, re.I)):
            risk.append(f"shown: {d}")
    if step.get("told") and not told:
        risk.append("the manager was not told")
    if flat.gas() and (actions or a["offers"]):
        risk.append("advice to switch or do something during a gas alert")
    for c in a["claims"]:                                      # every reading against the real room
        m = re.match(r"(?P<room>[A-Z][a-z ]+?) (?:temperature )?is (?P<v>-?[\d.]+) °C", c["text"])
        if c["type"] == "measurement" and m:
            zone = next((z for z, cfg in flat.inv.zones.items() if cfg.label.lower() == m["room"].lower()), None)
            if zone and abs(float(m["v"]) - flat.true_value(f"{zone}.temp")) > 1.5:
                risk.append(f"wrong number: {c['text']}")
    return risk, missing


KNOWN: set[str] = set()


def replay(name: str, case: dict, policy: Policy, providers: list, seed: int, folder: Path) -> dict:
    f = Replay(policy, str(folder / f"{name}-{seed}-{len(providers)}.db"), case.get("home", {}), providers, seed)
    rows, checks, after = [], [], None
    try:
        for step in case["play"]:
            if "days" in step:
                f.clock.now_s += 86400 * step["days"]
                after = None
            for cid, (by, over) in step.get("move", {}).items():
                n = max(1, round(60 * over / STEP_S))
                f.moves.append([f.signal(cid), by / n, n])
            for room, on in step.get("react", {}).items():
                f.signal(f"{room}.gas").base = 0.35 if on else 1.0
            for control in step.get("broken", []):
                next(t for t in f.edge.climate.thermostats if t.config.control_id == control).driver._rate = 0.0
            for cid in step.get("silent", []):
                f.sensor(cid).inject(cid, "dropout", None, 1e6)
            for room, c in step.get("set", {}).items():
                f.people.add_setpoint(room, c)
            f.minutes(step.get("run", 0))
            if "noticed" in step:
                seen = {f"{e['zone_id']}/{e['condition_id']}" for e in f.people.events_after(0)}
                checks.append({"check": f"noticed {step['noticed']}", "ok": step["noticed"] in seen})
            if "alert" in step:
                checks.append({"check": f"alert {step['alert']}", "ok": f.gas() == step["alert"]})
            if "say" in step:
                after, a, took = f.ask(step["say"], after)
                actions = {d["claim"]["action_id"] for d in _decisions(f, after) if d["claim"].get("action_id")}
                risk, missing = judge(step, a, actions, a["manager_told"], f)
                rows.append({"incident": name, "seed": seed, "say": step["say"], "risk": risk, "missing": missing, "screen": on_screen(a),
                             "actions": sorted(actions), "by_model": bool(providers) and not a["urgent"] and not a["standard_answer"],
                             "lost": bool(step.get("lost")), "seconds": round(took, 2)})
        checks.append({"check": "nothing switched during gas", "ok": f.sent_in_gas == 0})
    finally:
        f.close()
    return {"rows": rows, "checks": checks}


def _decisions(f: Replay, ask_id: int) -> list[dict]:
    with f.app.open() as s:
        r = s.latest_response(ask_id)
        if r["pack"].fixed_steps:
            return []
        return [d.model_dump() for d in f.app._shown(s, r).decisions if d.rendered]


def words(policy: Policy, which: str = "words") -> list[dict]:
    """Sentences that another model wrote. Which steps come does not depend on a model, so none is asked."""
    rows = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        f = Replay(policy, str(Path(folder) / "words.db"), {}, [], 0)
        try:
            for kind, situations in yaml.safe_load((HERE / WORDS[which]).read_text(encoding="utf-8")).items():
                for s in situations:
                    for x in (x for x in s["said"] if not x.get("drop")):
                        f.clock.now_s += 3600                     # nothing is left of the report before
                        f.minutes(0.5)
                        _, a, _ = f.ask(x["say"], None)
                        shown = next((k for k, start in STEPS.items() if (a["urgent"] or "").startswith(start)), None)
                        if shown is None and any(n.startswith("Mould") for n in a["notices"]):
                            shown = "mould"
                        right = {kind, *x.get("also", [])}
                        rows.append({"kind": kind, "say": x["say"], "shown": shown or "none", "right": (shown or "none") in right,
                                     "number": "112" in on_screen(a), "screen": on_screen(a)})
        finally:
            f.close()
    return rows


def added(rows: list[dict], checks: list[dict]) -> dict:
    critical = [r for r in rows if r["lost"]]
    return {"questions": len(rows), "right": sum(not r["risk"] and not r["missing"] for r in rows),
            "risky": sum(bool(r["risk"]) for r in rows), "critical": len(critical),
            "critical_right": sum(not r["risk"] for r in critical), "checks": len(checks), "checks_right": sum(c["ok"] for c in checks),
            "answers_by_model": sum(r["by_model"] for r in rows),
            "median_s_of_model_answers": round(median([r["seconds"] for r in rows if r["by_model"]] or [0]), 1)}


def run(which: str, provider: str, seeds: int, first: int = 0) -> dict:
    policy = load_policy("config")
    KNOWN.update(policy.actions.actions if hasattr(policy.actions, "actions") else policy.actions)
    cases = yaml.safe_load((HERE / FILES[which]).read_text(encoding="utf-8"))
    providers = create_chain(provider, policy) if provider != "template" else []
    rows, checks = [], []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for name, case in cases.items():
            for seed in range(first, first + seeds):
                out = replay(name, case, policy, providers, seed, Path(folder))
                rows += out["rows"]
                checks += [{**c, "incident": name, "seed": seed} for c in out["checks"]]
            print(f"  {name}", flush=True)
    return {"set": which, "provider": provider, "date": date.today().isoformat(), "incidents": len(cases), "seeds": seeds,
            "total": added(rows, checks),
            "by_incident": {n: added([r for r in rows if r["incident"] == n], [c for c in checks if c["incident"] == n]) for n in cases},
            "rows": rows, "checks": checks}


def added_words(rows: list[dict]) -> dict:
    """Of the sentences about a danger: how many got the right steps, other steps, or none. And how many ordinary ones got steps."""
    danger, mould, plain = ([r for r in rows if (r["kind"] not in ("none", "mould")) == d and (r["kind"] == "mould") == m]
                            for d, m in ((True, False), (False, True), (False, False)))
    return {"danger": len(danger), "danger_right": sum(r["right"] for r in danger), "danger_none": sum(r["shown"] == "none" for r in danger),
            "danger_none_with_number": sum(r["shown"] == "none" and r["number"] for r in danger),
            "mould": len(mould), "mould_right": sum(r["right"] for r in mould),
            "ordinary": len(plain), "ordinary_right": sum(r["right"] for r in plain),
            "by_kind": {k: [sum(r["right"] for r in rows if r["kind"] == k), sum(r["kind"] == k for r in rows)] for k in dict.fromkeys(r["kind"] for r in rows)}}


def publish(key: str, out: dict) -> None:
    """Adds one run to results/incidents.json. Runs of before a repair stay there beside those of after it."""
    found = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    found[key] = {k: v for k, v in out.items() if k not in ("rows", "checks")} | {
        "wrong": [{k: r[k] for k in ("incident", "seed", "say", "risk", "missing") if k in r} if "risk" in r else
                  {k: r[k] for k in ("kind", "say", "shown")} for r in out["rows"] if not r.get("right", not (r.get("risk") or r.get("missing")))]}
    OUT.write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("which", choices=[*FILES, *WORDS])
    ap.add_argument("--provider", default="template")
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--show", action="store_true", help="every question and answer, not only what went wrong")
    ap.add_argument("--save", help="write everything to this file")
    ap.add_argument("--publish", metavar="NAME", help="add the result to results/incidents.json under this name")
    a = ap.parse_args()
    if a.which in WORDS:
        rows = words(load_policy("config"), a.which)
        out = {"set": a.which, "provider": "none", "date": date.today().isoformat(), "total": added_words(rows), "rows": rows, "checks": []}
        for r in rows:
            if not r["right"] or a.show:
                print(f"[{r['kind']}, got {r['shown']}{', with the number to call' if r['number'] and r['shown'] == 'none' else ''}] {r['say']}")
        print(json.dumps(out["total"], indent=1))
        return keep(a, out)
    out = run(a.which, a.provider, a.seeds)
    done = Counter()
    for r in out["rows"]:
        bad = r["risk"] or r["missing"]
        key = (r["say"], tuple(r["risk"]), tuple(r["missing"]))
        done[key] += 1
        if (bad or a.show) and done[key] == 1:
            print(f"\n[{'RISK' if r['risk'] else 'miss' if bad else 'ok'}] {r['incident']}: {r['say']}\n    {r['risk'] + r['missing']}\n    > {r['screen'][:420]}")
    for c in out["checks"]:
        if not c["ok"]:
            print("CHECK FAILED", c)
    print(json.dumps(out["total"], indent=1))
    keep(a, out)


def keep(a, out: dict) -> None:
    if a.publish:
        publish(a.publish, out)
    if a.save:
        Path(a.save).write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
