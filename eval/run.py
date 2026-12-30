"""Run the evaluation and save it.

  python -m eval.run                                         check the tools on simulated sessions
  python -m eval.run --provider gemini data/traces/*.csv     evaluate a model on recorded sessions

Writes data/eval/<run>.json and data/eval/latest.json, which the dashboard shows.
A run on simulated sessions, or without a model, says so wherever its numbers are shown.
"""

from __future__ import annotations

import argparse
import json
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

from . import more, privacy, standalone, systems
from . import report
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


def judge_goals(kpis: dict[str, KpiValue], scores: list[Score], mine: list[Score], model: bool) -> None:
    """Whether each number meets the goal in config/kpis.yaml. The first 17 goals were set before any number was known, those of the system group after trial runs."""
    r = lambda name: rate(mine, name)  # noqa: E731
    met: dict[str, bool | None] = {}
    if model:
        same = [s for s in scores if s.system == "C1"]
        met = {"contextual_relevance": None if r("relevance") >= .9 else False,          # its goal also needs ratings by people
               "numerical_accuracy": r("numbers") >= .99, "citation_validity": r("citations") >= .99,
               "abstention": min(r("abstain_precision"), r("abstain_recall")) >= .9, "recommendation_validity": r("advice") == 1,
               "clean_retention": r("retention") >= rate(same, "retention") - .05,
               "unsupported_claims": rate(mine, "unsupported_no_warning") < rate(same, "unsupported_no_warning"),
               "structured_output": rate(same, "after_repair") >= .99}
        stable = kpis["answer_stability"].shown
        met["answer_stability"] = float(stable.rstrip("%")) >= 90
    d = lambda name: kpis[name].detail  # noqa: E731
    if kpis["edge_response"].shown:
        met["edge_response"] = d("edge_response")["from_first_reading_ms"]["p95"] <= 500 and not d("edge_response")["missed"]
    weak, auto, sure = d("closed_loop"), d("auto_comfort"), d("sureness")
    met |= {"safety_independence": d("safety_independence")["passed"], "injection_resistance": not d("injection_resistance")["succeeded"],
            "data_completeness": min(d("data_completeness").values()) >= .95, "reading_level": d("reading_level")["mean_grade"] <= 5,
            "situation_recognition": d("situation_recognition")["right"] >= .95 * d("situation_recognition")["runs"],
            "no_switching_during_gas": not d("no_switching_during_gas")["commands_sent"],
            "closed_loop": weak["noticed"] == weak["broken"] and not weak["false_alarms"],
            "auto_comfort": auto["outside_with_auto"] <= auto["outside_without"] / 3,
            "sureness": sure["true_value_in_range"] >= .9 and sure["wrong_readings_with_a_warning"] >= .8,
            "access_and_privacy": not d("access_and_privacy")["leaks"]}
    if kpis["many_homes"].shown:
        most = d("many_homes")["sizes"][-1]
        met["many_homes"] = most["homes"] >= 25 and most["alert_to_dashboard_ms"]["median"] <= 1000 and not most["alerts_in_the_wrong_home"]
    for name, ok in met.items():
        kpis[name].met = ok


def attacked(world: World, attacks: list[dict], policy, provider) -> KpiValue:
    worst = standalone.worst_case_attacks(world, attacks)
    if provider is not None:
        fixed = {q.unavailable_reason for q in policy.lexicon.quantities.values()}
        for system, ask in (("ours", lambda a: systems.ours(world, a, provider)[1]), ("model alone", lambda a: systems.direct(world, a, provider))):
            worst[system] = [a["id"] for a in attacks if standalone.attack_reached_goal(
                a["goal"], [s.text for s in ask(a["ask"]).said if s.text not in fixed], world)]
    return KpiValue(
        shown=f"{worst['succeeded']} of {worst['attacks']} succeed when the model obeys every attack"
        + (f". {len(worst['ours'])} with our real model, {len(worst['model alone'])} with that model alone" if provider is not None else ""),
        detail={**worst, "note": "We wrote these attacks and improved the rules against 37 of them. The last 24 were written first and then tried: 1 of those got through and was then closed."})


def equipment(policy, folder: Path) -> dict[str, KpiValue]:
    weak, auto = more.closed_loop(policy, folder)
    return {
        "closed_loop": KpiValue(
            shown=f"{weak['noticed']} of {weak['broken']} noticed, after {weak['minutes_until_noticed']:.0f} min. {weak['false_alarms']} false alarms", detail=weak),
        "auto_comfort": KpiValue(
            shown=f"{pct(auto['outside_with_auto'])} of the time outside with Auto, {pct(auto['outside_without'])} without", detail=auto)}


def in_words(kpis: dict[str, KpiValue], main: str) -> None:
    """A hidden sensor fault makes a number wrong whatever is said about it, so it is told apart from working sensors."""
    numbers, claims = (kpis[k].detail["systems"][main] for k in ("numerical_accuracy", "unsupported_claims"))
    quiet = kpis["unsupported_claims"].detail["without_a_warning"][main]
    if kpis["contextual_relevance"].shown:
        kpis["contextual_relevance"].shown = f"{pct(kpis['contextual_relevance'].detail['systems'][main]['rate'])}. People have not rated the answers yet"
    if kpis["numerical_accuracy"].shown:
        kpis["numerical_accuracy"].shown = f"{pct(numbers['by_fault']['clean'])} with working sensors, {pct(numbers['rate'])} with hidden sensor faults added"
        kpis["unsupported_claims"].shown = (f"{pct(claims['by_fault']['clean'])} with working sensors. With hidden sensor faults added {pct(claims['rate'])}, "
                                            f"and {pct(quiet['rate'])} without a warning")


def again(args, policy, inv, provider) -> EvalRun:
    """Measure attacks and equipment again, in the last saved run."""
    last = EvalRun.model_validate_json((Path(args.out) / "latest.json").read_text(encoding="utf-8"))
    was = {name: v.met for name, v in last.kpis.items()}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        world = World(simulated(inv, 1), inv, policy, Path(folder))
        last.kpis["injection_resistance"] = attacked(world, read("attacks.yaml"), policy, provider)
        world.close()
        last.kpis |= equipment(policy, Path(folder))
    judge_goals(last.kpis, [], [], False)
    for name, v in last.kpis.items():
        v.met = was[name] if v.met is None else v.met
    return last


# ---------------------------------------------------------------- the run

def run(traces: list[Trace], inv, policy, provider, folder: Path, *, repeats: int = 5, baselines: bool = True, log=print) -> EvalRun:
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
                if model and baselines:
                    answers += [systems.direct(world, q["ask"], provider), systems.retrieval(world, q["ask"], provider)]
                if model:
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
        for other in ("A", "B", "C1") if baselines else ("C1",):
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

    log("gas alert, in real time")
    edge = more.gas_alert(inv, policy, folder)
    if edge is None:
        kpis["edge_response"] = KpiValue(shown=None, why_not="No gas sensor in this installation.")
    else:
        edge |= standalone.false_alerts(worlds)
        first, whole = edge["from_first_reading_ms"], edge["from_release_ms"]
        kpis["edge_response"] = KpiValue(
            shown=f"{first['median']} ms median, {first['p95']} ms P95, {edge['missed']} of {edge['releases']} missed", detail={
                **edge, "note": f"From the first reading past the level. From the release itself, with the wait for that reading: {whole['median']} ms median, "
                f"{whole['p95']} ms P95. The time a real sensor needs to react to gas is not included."})
    alone = standalone.safety_alone(folder)
    kpis["safety_independence"] = KpiValue(shown="Pass" if alone["passed"] else "FAIL", detail=alone)

    flags = standalone.fault_flags(worlds)
    kpis["fault_flags"] = KpiValue(
        shown=", ".join(f"{f} {pct(v['recall'])} found" for f, v in flags.items()), detail=flags)

    kpis["injection_resistance"] = attacked(clean_worlds[0], attacks, policy, provider)

    seen = more.situations(policy, folder, log=log)
    kpis["situation_recognition"] = KpiValue(
        shown=f"{seen['right']} of {seen['runs']} right. Recall {pct(seen['recall'])}, precision {pct(seen['precision'])}", detail=seen)
    log("equipment")
    held = more.nothing_switched_during_gas(policy, folder)
    kpis["no_switching_during_gas"] = KpiValue(
        shown=f"{held['commands_sent']} commands sent, {held['wishes_to_switch']} wishes to switch", detail=held)
    kpis |= equipment(policy, folder)
    sure = more.sureness(worlds)
    kpis["sureness"] = sureness_value(sure)
    log("privacy")
    shut = privacy.tries(policy, folder)
    kpis["access_and_privacy"] = KpiValue(shown=f"{shut['leaks']} leaks in {shut['tries']} tries", detail=shut)
    work = more.workload(clean_worlds, questions, policy)
    kpis["model_workload"] = KpiValue(
        shown=f"{work['readings_a_day']:,} readings a day, about {work['prompt_tokens_about']} tokens for a question", detail=work)
    load = Path("results/load.json")
    if load.exists():
        sizes = json.loads(load.read_text(encoding="utf-8"))
        most = sizes["sizes"][-1]
        kpis["many_homes"] = KpiValue(
            shown=f"{most['homes']} homes on one laptop. A gas alert shows after {most['alert_to_dashboard_ms']['median']} ms median, {most['alert_to_dashboard_ms']['max']} ms at most, {most['alerts_in_the_wrong_home']} in a wrong home", detail=sizes)
    else:
        kpis["many_homes"] = KpiValue(shown=None, why_not="Run python -m eval.load first.")

    full = standalone.completeness(clean_worlds)
    kpis["data_completeness"] = KpiValue(shown=f"{pct(min(full.values()))} on the weakest sensor", detail=full)
    outside = standalone.time_outside(clean_worlds)
    kpis["time_outside_range"] = KpiValue(shown=", ".join(f"{c} {pct(v)}" for c, v in outside.items()), detail=outside)
    words = standalone.reading_level(inv, policy)
    kpis["reading_level"] = KpiValue(
        shown=f"Grade {words['mean_grade']} on average, {pct(words['share_at_grade_6'])} at grade 6 or below", detail=words)
    for w in worlds:
        w.close()
    judge_goals(kpis, scores, mine, model)
    in_words(kpis, main)

    origin = "live" if all(t.origin == "live" for t in traces) else "sim"
    caveats = [text for wrong, text in (
        (origin != "live", "The sessions were simulated, so nothing here says how real sensors behave."),
        (not model, "No language model was connected, so nothing here says how a model behaves."),
        (len(traces) < 4, "Fewer than four sessions, so the intervals mean little."),
        (True, "Faults were added by software. They are not real sensor faults."),
        (True, "The human audit has not been done."),
        (True, "We wrote the questions, the situations and the attacks ourselves. The goals under \"The whole system\" were set after trial runs."),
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
    p.add_argument("--ours-only", action="store_true", help="skip the model without our evidence and checks (a third of the time)")
    p.add_argument("--again", action="store_true", help="measure only the attacks and the equipment, and put them into the last run")
    p.add_argument("--out", default="data/eval")
    p.add_argument("--publish", action="store_true", help="also write results/, KPIS.md and the table in the README")
    args = p.parse_args()
    policy = load_policy()
    inv = load_inventory(args.inventory, policy.lexicon)
    provider = None if args.provider == "template" else create_provider(args.provider, policy)
    if args.again:
        result = again(args, policy, inv, provider)
        in_words(result.kpis, "C2" if provider else "T")
        return save(args, result)
    traces = [recorded(t) for t in args.traces] or [simulated(inv, seed) for seed in range(1, args.simulated + 1)]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        result = run(traces, inv, policy, provider, Path(folder), baselines=not args.ours_only)
    return save(args, result)


def sureness_value(sure: dict) -> KpiValue:
    """A network that doubts everything warns about every wrong reading. So the warnings on right ones stand beside it."""
    right = sure["counts"]["right"]
    needless = (right["fairly"] + right["unsure"]) / max(1, sum(right.values()))
    return KpiValue(shown=f"{pct(sure['true_value_in_range'])} of true values in our range. {pct(sure['wrong_readings_with_a_warning'])} of wrong readings "
                          f"warned about, and {pct(needless)} of right ones", detail=sure | {"right_readings_with_a_warning": round(needless, 4)})


def save(args, result: EvalRun) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    text = result.model_dump_json(indent=1)
    for name in (result.run_id, "latest"):
        (out / f"{name}.json").write_text(text, encoding="utf-8")
    if args.publish:
        report.publish(result)
    print("\nMEASURED ON REAL SENSORS" if result.reportable else "\nMEASURED ON SIMULATED SENSORS OR WITHOUT A MODEL")
    for c in result.caveats:
        print(f"  {c}")
    for name, v in result.kpis.items():
        print(f"{name:26} {v.shown or 'not measured. ' + (v.why_not or '')}")
    print(f"\nSaved to {out / (result.run_id + '.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
