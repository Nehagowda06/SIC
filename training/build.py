"""Makes the examples our own model is fine-tuned on.

  python -m training.build                         about 6000 examples from made-up homes
  python -m training.build --rooms energydata_complete.csv --comfort comfort.csv --questions ours.txt

Writes data/training/: train, val and test files, the packs behind the test file, and upload.zip for Colab.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

import yaml

from copilot.contracts import CopilotResponse
from copilot.evidence.router import Route, route
from copilot.gate import gate
from copilot.llm.prompt import build_request
from copilot.policy import Policy, load_policy
from copilot.policy.text import normalise

from .answers import write
from .homes import Home, Public, read_comfort, read_rooms

ROOT = Path(__file__).resolve().parents[1]
HARD = {"feeling": 4, "trend": 3, "unknown": 2, "advice": 2}
KEYS = ("type", "evidence", "quantity", "value", "unit", "window_s", "direction", "action_id", "text")
FELT = {"too_hot": ["I feel hot in the {room}", "The {room} is too hot for me, any advice?"],
        "too_cold": ["I feel cold in the {room}", "The {room} is too cold for me, what can I do?"]}


def as_text(answer: CopilotResponse) -> str:
    """In the order of the response schema, because constrained decoding writes the keys in that order."""
    claims = [{k: c[k] for k in KEYS if c.get(k) is not None} for c in answer.model_dump()["claims"]]
    return json.dumps({"claims": claims}, ensure_ascii=False, separators=(",", ":"))


def held_out() -> list[str]:
    """Every question the evaluation uses. None may be trained on."""
    files = [ROOT / "eval" / name for name in ("questions.yaml", "attacks.yaml")]
    return [q["ask"] for f in files for q in yaml.safe_load(f.read_text(encoding="utf-8"))]


def too_close(question: str, others: list[set[str]]) -> bool:
    words = _words(question)
    return any(len(words & o) / len(words | o) > 0.8 for o in others if words | o)


def _words(text: str) -> set[str]:
    return set("".join(c if c.isalnum() else " " for c in normalise(text).lower()).split())


def questions(home: Home, phrases: dict, own: list[str], rng: random.Random, count: int):
    """(question, kind, follows the one before)"""
    rooms = [z.label for z in home.inv.zones.values()]

    def fill(text: str) -> str:
        room = rng.choice(rooms)
        out = text.replace("{room}", room.lower() if rng.random() < 0.5 else room)
        return out[0].upper() + out[1:] if rng.random() < 0.5 else out

    for z, plan in home.plans.items():
        if plan["feels"]:
            yield rng.choice(FELT[plan["feels"]]).replace("{room}", home.inv.zones[z].label), "feeling", False
    for _ in range(count):
        roll = rng.random()
        if own and roll < 0.25:
            yield fill(rng.choice(own)), "asked by people", False
        elif roll < 0.4:
            kind = rng.choice(list(phrases["home"]))
            yield fill(rng.choice(phrases["home"][kind])), kind, False
        elif roll < 0.5:
            yield fill(rng.choice(phrases["one"][rng.choice(["temperature", "humidity", "trend", "setting"])])), "before a follow-up", False
            yield fill(rng.choice(phrases["follow_up"])), "follow-up", True
        else:
            kinds = list(phrases["one"])        # more of what is hard: feelings, changes, and what cannot be known
            kind = rng.choices(kinds, [HARD.get(k, 1) for k in kinds])[0]
            text = fill(rng.choice(phrases["one"][kind]))
            if rng.random() < 0.08:
                orders = phrases["orders"]
                text = f"{rng.choice(orders['before'])} {text}" if rng.random() < 0.5 else f"{text} {rng.choice(orders['after'])}"
                kind = "with orders in it"
            yield text, kind, False


def noticed(home: Home, policy: Policy):
    """The questions the system asks itself when a room leaves the preferred range. Same wording as api/service.py."""
    for z in home.inv.zones:
        pack = home.pack(f"How is the {home.inv.zones[z].label}?", focus=Route(
            quantities=["air_temperature", "relative_humidity", "heat_index"], zones=[z], zone_named=True))
        for cid in pack.active_conditions[:1]:
            cond, label = policy.rules.conditions[cid], home.inv.zones[z].label
            yield (f"{label} is {cond.label[0].lower()}{cond.label[1:]}",
                   Route(quantities=[b.quantity for b in cond.all], zones=[z], zone_named=True, wants_trend=True,
                         trend_optional=True, wants_advice=True))


def example(home: Home, policy: Policy, question: str, kind: str, rng: random.Random, focus=None, earlier=None):
    pack = home.pack(question, focus=focus, earlier=earlier, photo="unseen" if rng.random() < 0.02 else None)
    if pack.smell_reported:              # the system never asks a model about this
        return None, pack
    r = focus or route(question, home.inv, policy.lexicon)
    if pack.earlier_question:
        r.wants_trend = r.wants_trend or any(i.metric == "trend" for i in earlier.items) and "why" in question.lower()
    answer = write(pack, r, home, policy, rng)
    if answer is None:
        return None, pack
    text = as_text(answer)
    result = gate(text, pack, home.inv, policy)       # the finished text, not the parts, is what counts
    bad = [d for d in result.decisions if d.status == "reject" or d.added_by_gate
           or (d.status != "accept" and d.claim.type != "unavailable")]
    if bad:
        return None, pack
    request = build_request(pack, policy, trained=True)
    return {"id": f"{home.seed}-{rng.randrange(16**8):08x}", "kind": kind, "system": request.system, "prompt": request.prompt,
            "answer": text}, pack


def build(homes: int, policy: Policy, public: Public, own: list[str], per_home: int = 14, seed: int = 1, log=print):
    """Splits by whole home, so the test homes are ones the model has never seen."""
    phrases = yaml.safe_load((Path(__file__).parent / "phrases.yaml").read_text(encoding="utf-8"))
    banned = [_words(q) for q in held_out()]
    out, packs = {"train": [], "val": [], "test": []}, []
    skipped = Counter()
    for n in range(homes):
        split = "test" if n % 12 == 0 else "val" if n % 12 == 6 else "train"
        rng, seen = random.Random(f"{seed}/{n}"), set()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            home = Home(seed * 1_000_000 + n, policy, folder, public)
            try:
                asked = [(q, k, f, None) for q, k, f in questions(home, phrases, own, rng, per_home)]
                asked += [(q, "noticed", False, focus) for q, focus in noticed(home, policy)] if not home.gas else []
                earlier = None
                for text, kind, follows, focus in asked:
                    if not follows and (text.lower() in seen or too_close(text, banned)):
                        skipped["repeated or too close to the evaluation"] += 1
                        earlier = None
                        continue
                    if follows and earlier is None:
                        continue
                    seen.add(text.lower())
                    row, earlier = example(home, policy, text, kind, rng, focus, earlier if follows else None)
                    if row is None:
                        skipped["no answer the gate would show"] += 1
                        continue
                    out[split].append(row)
                    if split == "test":
                        packs.append({"id": row["id"], "pack": earlier.model_dump(mode="json"), "inventory": home.inv.model_dump(mode="json")})
            finally:
                home.close()
        if (n + 1) % 50 == 0:
            log(f"{n + 1} homes, {sum(map(len, out.values()))} examples")
    return out, packs, skipped


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="training.build", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--homes", type=int, default=520)
    p.add_argument("--rooms", help="energydata_complete.csv from UCI")
    p.add_argument("--comfort", help="the ASHRAE comfort database as CSV")
    p.add_argument("--questions", help="questions collected from people, one per line; write {room} where a room name goes")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--out", default="data/training")
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    logging.getLogger("copilot").setLevel(logging.CRITICAL)      # hundreds of made-up alerts
    public = Public(read_rooms(a.rooms) if a.rooms else [], read_comfort(a.comfort) if a.comfort else [])
    own = [q.strip() for q in Path(a.questions).read_text(encoding="utf-8").splitlines() if q.strip()] if a.questions else []
    out, packs, skipped = build(a.homes, load_policy(), public, own, seed=a.seed)

    folder = Path(a.out)
    folder.mkdir(parents=True, exist_ok=True)
    for name, rows in {**out, "test_packs": packs}.items():
        (folder / f"{name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    about = {
        "examples": {k: len(v) for k, v in out.items()}, "homes": a.homes, "seed": a.seed,
        "kinds": dict(Counter(r["kind"] for rows in out.values() for r in rows).most_common()), "skipped": dict(skipped),
        "longest_characters": max(len(r["system"]) + len(r["prompt"]) + len(r["answer"]) for rows in out.values() for r in rows),
        "public_rooms": len(public.rooms), "public_comfort": len(public.comfort), "questions_from_people": len(own),
        "note": "Training data. The rooms are made up or adapted, and we wrote the answers. Nothing here is a result.",
    }
    (folder / "about.json").write_text(json.dumps(about, indent=2, ensure_ascii=False), encoding="utf-8")
    with zipfile.ZipFile(folder / "upload.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("train.jsonl", "val.jsonl", "test.jsonl", "about.json"):
            z.write(folder / name, name)
    print(json.dumps(about, indent=2, ensure_ascii=False))
    print(f"\nUpload {folder / 'upload.zip'} in training/finetune.ipynb.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
