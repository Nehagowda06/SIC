"""Checks what the fine-tuned model wrote for the homes it has never seen.

  python -m training.check data/training/predictions.jsonl       the file the notebook makes
  python -m training.check --url http://127.0.0.1:8081/v1        ask the finished model through llama-server

This tells us whether the training worked. It is not a KPI: the homes are made up and the gate
marks its own homework here. Real results come from `python -m eval.run --provider own` on recorded sessions.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

from copilot.contracts import EvidencePack, Inventory
from copilot.gate import gate
from copilot.llm.openai_compat import OpenAICompatProvider
from copilot.llm.prompt import build_request
from copilot.policy import Policy, load_policy


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _facts(claims: list[dict]) -> set:
    """What an answer says, without its wording."""
    return {(c["type"], c.get("quantity"), c.get("action_id"), tuple(sorted(c["evidence"]))) for c in claims
            if c["type"] != "hypothesis"}


def score(tests: list[dict], packs: list[dict], answers: dict[str, str], policy: Policy) -> dict:
    n, by_id, stopped = Counter(), {p["id"]: p for p in packs}, Counter()
    for t in tests:
        if t["id"] not in answers:
            continue
        p = by_id[t["id"]]
        result = gate(answers[t["id"]], EvidencePack.model_validate(p["pack"]), Inventory.model_validate(p["inventory"]), policy)
        n["answers"] += 1
        n["right format"] += result.schema_ok
        shown = []
        for d in result.decisions:
            if d.added_by_gate:
                n["unknowns it left out"] += 1
                continue
            if d.claim is None:
                continue
            n["claims"] += 1
            if d.status == "reject":
                stopped[d.rule] += 1
                continue
            n["claims shown"] += 1
            n["claims in its own words"] += d.status == "accept"
            shown.append(d.claim.model_dump(mode="json"))
        want, got = _facts(json.loads(t["answer"])["claims"]), _facts(shown)
        n["wanted"] += len(want)
        n["found"] += len(want & got)
    share = lambda a, b: round(n[a] / n[b], 3) if n[b] else None
    return {
        "answers": n["answers"], "right_format": share("right format", "answers"),
        "claims_the_gate_shows": share("claims shown", "claims"),
        "shown_in_its_own_words": share("claims in its own words", "claims"),
        "wanted_facts_found": share("found", "wanted"), "unknowns_it_left_out": n["unknowns it left out"],
        "claims_stopped_by_rule": dict(stopped.most_common()),
        "note": "A check of the training on made-up homes, not a KPI.",
    }


def ask(url: str, tests: list[dict], packs: list[dict], policy: Policy) -> tuple[dict[str, str], list[float]]:
    provider, by_id, out, took = OpenAICompatProvider(url, "own", name="own", trained=True), {p["id"]: p for p in packs}, {}, []
    for t in tests:
        started = time.perf_counter()
        out[t["id"]] = provider.generate(build_request(EvidencePack.model_validate(by_id[t["id"]]["pack"]), policy, trained=True)).text
        took.append(time.perf_counter() - started)
    return out, took


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="training.check", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("predictions", nargs="?", help="predictions.jsonl from the notebook")
    p.add_argument("--url", help="ask a running llama-server instead")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--data", default="data/training")
    a = p.parse_args(argv)
    if bool(a.predictions) == bool(a.url):
        p.error("give a predictions file or --url")
    sys.stdout.reconfigure(encoding="utf-8")
    policy, folder = load_policy(), Path(a.data)
    tests, packs = read(folder / "test.jsonl"), read(folder / "test_packs.jsonl")
    if a.limit:
        tests = tests[: a.limit]
    took: list[float] = []
    if a.url:
        answers, took = ask(a.url, tests, packs, policy)
    else:
        answers = {r["id"]: r["answer"] for r in read(Path(a.predictions))}
    result = score(tests, packs, answers, policy)
    if not result["answers"]:
        print("None of these answers belong to this test file. Was the data rebuilt after the upload?", file=sys.stderr)
        return 1
    if took:
        result["seconds_per_answer"] = {"median": round(statistics.median(took), 1), "slowest": round(max(took), 1)}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
