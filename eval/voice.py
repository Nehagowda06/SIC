"""How well spoken questions are understood, on recordings that nothing was made on.

    python -m eval.voice dev <folder>    for choosing the model and its limits, as often as we like. Never report this
    python -m eval.voice new <folder>    other speakers. Opened once

The folder holds `list.json` and `wav/`, made from SLURP (Bastianelli et al., EMNLP 2020, people talking to a home
assistant, CC BY-NC 4.0, so for tests only) and CMU ARCTIC (five Indian speakers who read sentences aloud), and `own.json`
with `own/`: our own questions, spoken by four computer voices. Two of those voices are Indian. No person has spoken them.
"""

from __future__ import annotations

import json
import random
import re
import statistics
import sys
import wave
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

import numpy as np

from copilot.api.voice import Ears, ear_folder, expected_words
from copilot.evidence.router import route
from copilot.policy import load_inventory, load_policy

# Set before the test. Wrong words count on the near recordings of the home assistant: our screen is an arm's length away.
GOALS = {"wrong_words_near": 0.10, "own_questions_as_if_typed_quiet": 0.90, "wrongly_taken_for_an_emergency": 0.001, "heard_words_in_nothing": 0}
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
SAME = {"ok": "okay", "won't": "will not", "can't": "can not", "cannot": "can not", "mr": "mister", "mrs": "missus", "dr": "doctor", "tv": "t v",
        "pm": "p m", "am": "a m", "email": "e mail", "emails": "e mails", "colour": "color", "favourite": "favorite", "percent": "per cent",
        "gonna": "going to", "wanna": "want to", "alright": "all right"}


def number(n: int) -> str:
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (f" {ONES[n % 10]}" if n % 10 else "")
    if n < 1000:
        return f"{ONES[n // 100]} hundred" + (f" {number(n % 100)}" if n % 100 else "")
    if n < 10_000 and n % 1000:
        return f"{number(n // 100)} {number(n % 100)}"
    return f"{number(n // 1000)} thousand" if n < 1_000_000 else str(n)


def words(text: str) -> list[str]:
    """Both sides in one spelling, so "7 PM" and "seven p.m." are the same words."""
    t = text.lower().replace("’", "'").replace("%", " percent ").replace("&", " and ")
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)
    t = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", t)
    t = re.sub(r"\d+", lambda m: f" {number(int(m[0]))} ", re.sub(r"(\d+)[:.](\d+)", r"\1 \2", t))
    t = re.sub(r"\b([ap])\.m\.?", r"\1 m", t)
    t = re.sub(r"[^\w' ]+", " ", t)
    t = " ".join(SAME.get(w, w) for w in t.split())
    return re.sub(r"'", "", t).split()


def wrong(said: list[str], heard: list[str]) -> int:
    """Words to change, add or drop until both are equal."""
    row = list(range(len(heard) + 1))
    for i, a in enumerate(said, 1):
        last, row[0] = row[0], i
        for j, b in enumerate(heard, 1):
            last, row[j] = row[j], min(last + (a != b), row[j] + 1, row[j - 1] + 1)
    return row[-1]


def share(rows: list[dict]) -> float:
    return sum(r["wrong"] for r in rows) / sum(r["words"] for r in rows)


def between(rows: list[dict], n: int = 2000) -> list[float]:
    """95% interval, drawing whole speakers."""
    by, rng = defaultdict(lambda: [0, 0]), random.Random(1)
    for r in rows:
        by[r["speaker"]][0] += r["wrong"]
        by[r["speaker"]][1] += r["words"]
    people = list(by.values())
    drawn = sorted((lambda p: sum(x[0] for x in p) / sum(x[1] for x in p))(rng.choices(people, k=len(people))) for _ in range(n))
    return [round(drawn[int(n * q)], 4) for q in (0.025, 0.975)]


def noisy(data: bytes, db: float, seed: int) -> bytes:
    """The sound of a fan or a road under the voice: noise with more low than high tones, `db` below the voice."""
    import io
    with wave.open(io.BytesIO(data)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float)
    spectrum = np.fft.rfft(np.random.default_rng(seed).normal(size=len(x)))
    spectrum /= np.sqrt(np.maximum(np.arange(len(spectrum)), 20))
    n = np.fft.irfft(spectrum, len(x))
    loud = np.sort(x**2)[len(x) // 2:].mean() ** 0.5         # the half in which somebody speaks
    x = x + n / n.std() * loud / 10 ** (db / 20)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(np.clip(x, -32768, 32767).astype("<i2").tobytes())
    return out.getvalue()


def recordings(ears: Ears, folder: Path, split: str) -> dict:
    sets, policy, inv = defaultdict(list), load_policy(), load_inventory("config/inventory.sim.yaml", load_policy().lexicon)
    urgent = {k for k, r in policy.lexicon.occupant_reports.items() if r.urgent}
    false_alarm, missed, took = 0, 0, []
    for r in json.loads((folder / "list.json").read_text(encoding="utf-8")):
        if r["split"] != split:
            continue
        start = perf_counter()
        heard = ears.listen((folder / "wav" / r["file"]).read_bytes())
        took.append(perf_counter() - start)
        said = words(r["text"])
        row = {**r, "words": len(said), "wrong": wrong(said, words(heard.text)), "heard": heard.text, "sure": heard.sure, "how": heard.how_sure}
        sets[r["set"]].append(row)
        a, b = (bool(urgent & set(route(t, inv, policy.lexicon).reports)) if t else False for t in (r["text"], heard.text))
        false_alarm, missed = false_alarm + (b and not a), missed + (a and not b)
    (folder / f"rows-{split}.json").write_text(json.dumps(sets, ensure_ascii=False), encoding="utf-8")
    everything = [r for rows in sets.values() for r in rows]
    out = {name: {"recordings": len(rows), "speakers": len({r["speaker"] for r in rows}), "wrong_words": round(share(rows), 4),
                  "wrong_words_95": between(rows), "asked_at_once": round(statistics.mean(r["sure"] for r in rows), 4),
                  "wrong_words_when_asked_at_once": round(share([r for r in rows if r["sure"]]), 4),
                  "wrong_words_when_shown_first": round(share([r for r in rows if not r["sure"]] or [{"wrong": 0, "words": 1}]), 4)}
           for name, rows in sorted(sets.items())}
    slurp = [r for r in everything if r["file"].startswith("slurp")]
    return {"sets": out, "native_speakers": round(share([r for r in slurp if r["native"]]), 4),
            "other_speakers": round(share([r for r in slurp if not r["native"]]), 4),
            "wrongly_taken_for_an_emergency": false_alarm, "of": len(everything),
            "seconds_half": round(statistics.median(took), 2), "seconds_95": round(sorted(took)[int(len(took) * 0.95)], 2)}


def own_questions(ears: Ears, folder: Path, voices: tuple[str, ...]) -> dict:
    """The same steps and the same quantities as when the question is typed. Then the answer is the same too."""
    policy = load_policy()
    inv = load_inventory("config/inventory.sim.yaml", policy.lexicon)
    urgent = {k for k, r in policy.lexicon.occupant_reports.items() if r.urgent}

    def means(text: str, kind: str):
        r = route(text or "-", inv, policy.lexicon)
        steps = tuple(sorted(urgent & set(r.reports)))
        return steps if kind in ("unwell", "gas", "fire") else (steps, r.quantities, r.abstain_on, r.zones, r.reports, r.wants_trend, r.wants_advice, r.stats)
    out, rows = {}, []
    for noise in (None, 10):
        count = defaultdict(lambda: [0, 0, 0])
        for i, q in enumerate(json.loads((folder / "own.json").read_text(encoding="utf-8"))):
            if q["voice"] not in voices:
                continue
            data = (folder / "own" / q["file"]).read_bytes()
            heard = ears.listen(noisy(data, noise, i) if noise else data)
            same = means(heard.text, q["kind"]) == means(q["text"], q["kind"])
            group = count["emergency" if q["kind"] in ("unwell", "gas", "fire") else "question"]
            group[0] += 1
            group[1] += same
            group[2] += not same and not heard.sure
            if not same:
                rows.append((noise, q["voice"], q["kind"], q["text"], heard.text, heard.sure))
        out["quiet" if noise is None else f"fan noise, {noise} dB below the voice"] = {
            k: {"spoken": n, "same_as_typed": round(ok / n, 4), "wrong_but_shown_first": shown} for k, (n, ok, shown) in count.items()}
    (folder / "own-wrong.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    return out


def nothing_said(ears: Ears, n: int = 60) -> dict:
    """Silence and noise must give no question."""
    import io
    made = 0
    for i in range(n):
        g = np.random.default_rng(i)
        x = g.normal(size=16000 * 4) * (0, 30, 300, 1500)[i % 4]
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(np.clip(x, -32768, 32767).astype("<i2").tobytes())
        made += bool(ears.listen(out.getvalue()).text)
    return {"recordings": n, "heard_words_in_nothing": made}


def main(argv: list[str]) -> None:
    split, folder = argv[0], Path(argv[1])
    ears = Ears(ear_folder(), expected_words(load_policy().lexicon))
    voices = ("Microsoft Heera", "Microsoft Ravi") if split == "new" else ("Microsoft George", "Microsoft Susan")
    result = {**recordings(ears, folder, split), "own_questions_by_computer_voices": own_questions(ears, folder, voices), "nothing_said": nothing_said(ears)}
    print(json.dumps(result, indent=1, ensure_ascii=False))
    if split == "new":
        path = Path("results/voice.json")
        kept = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        path.write_text(json.dumps({**kept, "goals": GOALS, "model": ears.name, **result, "measured_utc": datetime.now(UTC).isoformat(timespec="seconds")},
                                   indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main(sys.argv[1:])
