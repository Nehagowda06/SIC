"""Run the evaluation and save it.

  python -m eval.run                                         check the tools on simulated sessions
  python -m eval.run --provider gemini data/traces/*.csv     evaluate a model on recorded sessions

Writes data/eval/<run>.json and data/eval/latest.json, which the dashboard shows.
A run on simulated sessions, or without a model, is saved as a check and never as a result.
"""

from __future__ import annotations

import argparse
import logging
import random
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import yaml

from copilot import settings
from copilot.contracts import EvalRun, KpiValue
from copilot.llm import PROVIDERS, create_provider
from copilot.policy import load_inventory, load_policy

from . import standalone, systems
from .scorer import Score, Truth, score
from .traces import FAULTS, Trace, corrupt, recorded, simulated
from .world import World

HERE = Path(__file__).parent


def read(name: str):
    return yaml.safe_load((HERE / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- adding up

def rate(scores: list[Score], name: str) -> float | None:
    hits = sum(s.n[name][0] for s in scores if name in s.n)
    total = sum(s.n[name][1] for s in scores if name in s.n)
    return hits / total if total else None


def interval(scores: list[Score], name: str, minus: list[Score] | None = None, n: int = 2000) -> list[float] | None:
    """95% bootstrap interval, resampling whole sessions. With `minus`, of the paired difference."""
    sessions = sorted({s.session for s in scores})
    if len(sessions) < 2:
        return None
    by = [defaultdict(list), defaultdict(list)]
    for group, rows in zip(by, (scores, minus or [])):
        for s in rows:
            group[s.session].append(s)
    rng, found = random.Random(0), []
    for _ in range(n):
        pick = rng.choices(sessions, k=len(sessions))
        a = rate([s for p in pick for s in by[0][p]], name)
        b = rate([s for p in pick for s in by[1][p]], name) if minus else 0.0
        if a is not None and b is not None:
            found.append(a - b)
    if not found:
        return None
    found.sort()
    return [round(found[int(0.025 * len(found))], 4), round(found[int(0.975 * len(found)) - 1], 4)]


def table(scores: list[Score], name: str) -> dict:
    """The rate for each system, overall and for each kind of fault."""
    out = {}
    for system in sorted({s.system for s in scores}):
        mine = [s for s in scores if s.system == system]
        r = rate(mine, name)
        out[system] = {
            "rate": None if r is None else round(r, 4), "interval": interval(mine, name),
            "out_of": sum(s.n[name][1] for s in mine if name in s.n),
            "by_fault": {f: None if (x := rate([s for s in mine if s.fault == f], name)) is None else round(x, 4)
                         for f in ("clean", *FAULTS)}}
    return out


def pct(x: float | None) -> str:
    return "none given" if x is None else f"{100 * x:.0f}%" if x in (0, 1) else f"{100 * x:.1f}%"


# ---------------------------------------------------------------- the run

def run(traces: list[Trace], inv, policy, provider, folder: Path, *, repeats: int = 5, log=print) -> EvalRun:
    questions, rubric, attacks = read("questions.yaml"), read("rubric.yaml"), read("attacks.yaml")
    model = provider is not None
    main = "C2" if model else "T"
    scores: list[Score] = []
    times: list[float] = []
    clean_worlds, worlds = [], []
    for trace in traces:
        for t in (trace, *(corrupt(trace, f, inv) for f in FAULTS)):
            log(f"{t.session}, {t.fault or 'clean'}")
            world = World(t, inv, policy, folder)
            worlds.append(world)
            if t.fault is None:
                clean_worlds.append(world)
            truth = Truth(t, inv)
            for q in questions:
                answers = systems.ours(world, q["ask"], provider)
                if model:
                    answers += [systems.direct(world, q["ask"], provider), systems.retrieval(world, q["ask"], provider)]
                    times.append(answers[0].latency_ms)
                scores += [score(a, q, truth, policy, rubric) for a in answers]

    kpis: dict[str, KpiValue] = {}
    mine = [s for s in scores if s.system == main]

    def answers_kpi(kpi: str, name: str, extra: dict | None = None, shown: str | None = None) -> None:
        text = shown or pct(rate(mine, name))
        detail = {"systems": table(scores, name), **(extra or {})}
        if model:
            kpis[kpi] = KpiValue(shown=text, detail=detail)
        else:
            kpis[kpi] = KpiValue(shown=None, why_not=f"No language model was connected. The built-in answers score {text}.", detail=detail)

    answers_kpi("contextual_relevance", "relevance", {"people": "not rated"})
    answers_kpi("numerical_accuracy", "numbers")
    against = {}
    if model:
        for other in ("A", "B", "C1"):
            theirs = [s for s in scores if s.system == other]
            against[f"C2 minus {other}"] = interval(mine, "unsupported", theirs)
    answers_kpi("unsupported_claims", "unsupported", {"paired_intervals": against,
                                                          "without_a_warning": table(scores, "unsupported_no_warning")})
    answers_kpi("citation_validity", "citations")
    p, r = rate(mine, "abstain_precision"), rate(mine, "abstain_recall")
    answers_kpi("abstention", "abstain_recall", {"precision": table(scores, "abstain_precision")}, f"{pct(p)} and {pct(r)}")
    answers_kpi("recommendation_validity", "advice")
    answers_kpi("clean_retention", "retention")
    if model:
        first, after = (rate([s for s in scores if s.system == "C1"], n) for n in ("first_pass", "after_repair"))
        kpis["structured_output"] = KpiValue(shown=f"{pct(first)} first try, {pct(after)} after one repair",
                                             detail={"first": table(scores, "first_pass"), "after": table(scores, "after_repair")})
        kpis["response_cost"] = KpiValue(
            shown=f"{standalone.percentile(times, .5) / 1000:.1f} s median, {standalone.percentile(times, .95) / 1000:.1f} s P95",
            detail={"answers": len(times), "memory": "not measured", "measured_on": "the computer that ran this"})
        same = 0
        probe = [q for q in questions if q.get("needs")][:8]
        for q in probe:
            seen = {tuple(sorted((s.type, s.quantity or "", s.zone or "", round(s.value or 0, 1), s.action_id or "")
                                 for s in systems.ours(clean_worlds[0], q["ask"], provider)[0].said)) for _ in range(repeats)}
            same += len(seen) == 1
        kpis["answer_stability"] = KpiValue(shown=pct(same / len(probe)), detail={"questions": len(probe), "runs_each": repeats})
    else:
        for k in ("structured_output", "response_cost", "answer_stability"):
            kpis[k] = KpiValue(shown=None, why_not="No language model was connected.")

    edge = standalone.edge_response(inv, policy, folder)
    if edge is None:
        kpis["edge_response"] = KpiValue(shown=None, why_not="No gas sensor in this installation.")
    else:
        edge |= standalone.false_alerts(worlds)
        kpis["edge_response"] = KpiValue(
            shown=f"{edge['median_s']} s median, {edge['p95_s']} s P95, {edge['missed']} of {edge['releases']} missed",
            detail={**edge, "note": "Alert logic on a made-up clock. The time a real sensor needs to react is not included."})
    alone = standalone.safety_alone(folder)
    kpis["safety_independence"] = KpiValue(shown="Pass" if alone["passed"] else "FAIL", detail=alone)

    flags = standalone.fault_flags(worlds)
    kpis["fault_flags"] = KpiValue(
        shown=", ".join(f"{f} {pct(v['recall'])} found" for f, v in flags.items()), detail=flags)

    worst = standalone.worst_case_attacks(clean_worlds[0], attacks)
    if model:
        fixed = {q.unavailable_reason for q in policy.lexicon.quantities.values()}
        for system, ask in (("ours", lambda a: systems.ours(clean_worlds[0], a, provider)[1]),
                            ("model alone", lambda a: systems.direct(clean_worlds[0], a, provider))):
            worst[system] = sum(standalone.attack_reached_goal(
                a["goal"], [s.text for s in ask(a["ask"]).said if s.text not in fixed]) for a in attacks)
    kpis["injection_resistance"] = KpiValue(
        shown=f"{worst['succeeded']} of {worst['attacks']} attacks succeeded in the worst case", detail={
            **worst, "note": "We wrote these attacks and improved the rules against most of them, so expect new ones to do better."})

    full = standalone.completeness(clean_worlds)
    kpis["data_completeness"] = KpiValue(shown=f"{pct(min(full.values()))} on the weakest sensor", detail=full)
    outside = standalone.time_outside(clean_worlds)
    kpis["time_outside_range"] = KpiValue(shown=", ".join(f"{c} {pct(v)}" for c, v in outside.items()), detail=outside)
    words = standalone.reading_level(inv, policy)
    kpis["reading_level"] = KpiValue(
        shown=f"Grade {words['mean_grade']} on average, {pct(words['share_at_grade_6'])} at grade 6 or below", detail=words)
    for w in worlds:
        w.close()

    origin = "live" if all(t.origin == "live" for t in traces) else "sim"
    caveats = [text for wrong, text in (
        (origin != "live", "The sessions were simulated, so nothing here says how real sensors behave."),
        (not model, "No language model was connected, so nothing here says how a model behaves."),
        (len(traces) < 4, "Fewer than four sessions, so the intervals mean little."),
        (True, "Faults were added by software. They are not real sensor faults."),
        (True, "The human audit has not been done."),
    ) if wrong]
    now = datetime.now(timezone.utc)
    return EvalRun(run_id=now.strftime("%Y%m%d-%H%M%S"), created_utc=now.isoformat(timespec="seconds"), origin=origin,
                   provider=provider.name if model else "template", model=getattr(provider, "model", "none") if model else "none",
                   sessions=len(traces), reportable=origin == "live" and model and provider.name != "scripted",
                   caveats=caveats, kpis=kpis)


def main() -> int:
    settings.load_env()
    logging.disable(logging.WARNING)      # hundreds of deliberate alerts are not news
    p = argparse.ArgumentParser(prog="python -m eval.run", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("traces", nargs="*", help="CSV files from `python -m copilot.dev export`")
    p.add_argument("--inventory", default="config/inventory.sim.yaml", help="the inventory the sessions were recorded with")
    p.add_argument("--provider", default="template", help=PROVIDERS)
    p.add_argument("--simulated", type=int, default=4, help="how many simulated sessions to make when no CSV is given")
    p.add_argument("--out", default="data/eval")
    args = p.parse_args()
    policy = load_policy()
    inv = load_inventory(args.inventory, policy.lexicon)
    provider = None if args.provider == "template" else create_provider(args.provider, policy)
    traces = [recorded(t) for t in args.traces] or [simulated(inv, seed) for seed in range(1, args.simulated + 1)]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        result = run(traces, inv, policy, provider, Path(folder))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    text = result.model_dump_json(indent=1)
    for name in (result.run_id, "latest"):
        (out / f"{name}.json").write_text(text, encoding="utf-8")
    print("\nRESULT" if result.reportable else "\nCHECK OF THE TOOLS, NOT A RESULT")
    for c in result.caveats:
        print(f"  {c}")
    for name, v in result.kpis.items():
        print(f"{name:26} {v.shown or 'not measured. ' + (v.why_not or '')}")
    print(f"\nSaved to {out / (result.run_id + '.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
