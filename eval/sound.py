"""Does the app notice when a machine sounds different? On public recordings of fans and pumps.

    python -m eval.sound get dev <folder>       downloads, and makes one sketch of each recording (about 2 GB, many minutes)
    python -m eval.sound dev <folder>           the part that the method was chosen on. Never report it
    python -m eval.sound get new <folder>       the sealed part
    python -m eval.sound new <folder>           writes results/sound.json

Two collections, for tests only and not in the repository:
- DCASE 2020, task 2 (MIMII and ToyADMOS, CC BY-NC-SA 4.0): fans and pumps, recorded in a quiet room, with the noise of a real
  factory mixed in by its authors. The broken ones were broken on purpose: unbalanced, clogged, leaking, wrong voltage.
  dev: machines 00, 02, 04, 06. new: machines 01, 03, 05.
- MIMII DG, fans, where the working conditions or the surroundings also change. dev: section 00. new: sections 01 and 02.
- Voices: CMU ARCTIC, one speaker for each part. WE mix them into healthy recordings.
Every recording is 10 seconds long. Nobody knows how far apart in time they were made, so how a machine drifts over weeks is NOT
tested, and false reports per month are not known. No microphone of ours was used.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import time
import wave
import zipfile
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from copilot.contracts.sound import SoundRule
from copilot.quality import sound as ear

GOALS = {                        # written down before the sealed part was opened
    "changed_found": 0.90,       # broken machines, by 24 recordings together, mean over the machines
    "false_change": 0.02,        # at most: healthy machines
    "false_with_voices": 0.02,   # at most: somebody speaks in every fourth recording, as loud as the machine
    "false_with_visits": 0.05,   # at most: another machine runs nearby in every fourth recording, 6 dB quieter
    "recordings_until_noticed": 24,      # at most, median
}
ZENODO = "https://zenodo.org/api/records"
FILES = {"dev": [(3678171, "dev_data_fan.zip"), (3678171, "dev_data_pump.zip"), (6529888, "fan.zip")],
         "new": [(3727685, "eval_data_train_fan.zip"), (3727685, "eval_data_train_pump.zip"), (3841772, "eval_data_test_fan.zip"),
                 (3841772, "eval_data_test_pump.zip"), (3951620, "eval_data_list.csv"), (6529888, "fan.zip")]}
SECTIONS = {"dev": ("section_00",), "new": ("section_01", "section_02")}
VOICE = {"dev": "bdl", "new": "slt"}
VOICES = [f"arctic_a{n:04d}" for n in range(1, 61)]


def read(path: str | Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        assert w.getframerate() == 16000 and w.getsampwidth() == 2
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels())[:, 0] / 32768


def with_(x: np.ndarray, other: np.ndarray, db: float) -> np.ndarray:
    """`other` added at so many dB above or below `x`."""
    o = np.resize(other, len(x))
    return x + o * np.sqrt(np.mean(x ** 2) / max(1e-12, np.mean(o ** 2))) * 10 ** (db / 20)


def sketches(job: tuple) -> np.ndarray:
    """Of one recording: alone, with a voice, and with another machine nearby."""
    path, voice, other = job
    x = read(path)
    return np.stack([ear.sketch(y, 16000) for y in ((x, with_(x, read(voice), 0), with_(x, read(other), -6)) if voice else (x,))])


def get(part: str, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    jobs = [(f"{ZENODO}/{r}/files/{n}/content", folder / n) for r, n in FILES[part]]
    jobs += [(f"http://festvox.org/cmu_arctic/cmu_arctic/cmu_us_{VOICE[part]}_arctic/wav/{v}.wav", folder / f"{VOICE[part]}-{v}.wav") for v in VOICES]
    runs = [subprocess.Popen(["curl", "-sSfL", "--retry", "8", "--retry-all-errors", "-o", str(to), url]) for url, to in jobs if not to.exists()]
    while any(p.poll() is None for p in runs):
        time.sleep(20)
        print(f"{sum(f.stat().st_size for f in folder.iterdir() if f.is_file()) / 1e6:.0f} MB", flush=True)
    assert not any(p.returncode for p in runs), "a download failed"
    truth, kind = {}, ""
    rows = []
    for _, name in FILES[part]:
        if name.endswith(".zip"):
            with zipfile.ZipFile(folder / name) as z:
                wanted = [n for n in z.namelist() if n.endswith(".wav") and (name != "fan.zip" or any(s in n for s in SECTIONS[part]))]
                z.extractall(folder / Path(name).stem, wanted)
            rows += [(folder / Path(name).stem / n, name) for n in wanted]
    if part == "new":
        for row in csv.reader(open(folder / "eval_data_list.csv", encoding="utf-8")):
            if len(row) == 1:
                kind = row[0].strip()
            elif len(row) == 3:
                truth[kind, row[0].strip()] = row[2].strip() == "1"
    table = []
    for path, zipped in rows:
        f = path.name
        if zipped == "fan.zip":
            machine, train, bad = "dg-fan-" + f[8:10], "_train_" in f, "_anomaly_" in f
        else:
            kind = "fan" if "fan" in zipped else "pump"
            machine, train = f"{kind}-{f.split('id_')[1][:2]}", path.parent.name == "train"
            bad = not train and (truth[kind, f] if part == "new" else f.startswith("anomaly"))
        table.append((str(path), machine, train, bad, "_target_" in f))
    table.sort()
    rng = np.random.default_rng(11)
    fine = [t for t in table if not t[3]]
    voices = [str(folder / f"{VOICE[part]}-{v}.wav") for v in VOICES]
    jobs = []
    for path, machine, train, bad, target in table:
        other = next(o for o in (fine[rng.integers(len(fine))] for _ in range(1000)) if o[1] != machine)
        jobs.append((path, None if bad else voices[rng.integers(len(voices))], other[0]))
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        made = list(pool.map(sketches, jobs, chunksize=20))
    empty = np.full((3, ear.BANDS), np.nan, np.float32)
    np.savez(folder / f"{part}.npz", s=np.stack([np.r_[m, empty][:3] for m in made]), machine=[t[1] for t in table],
             train=[t[2] for t in table], bad=[t[3] for t in table], target=[t[4] for t in table])
    print(f"{len(table)} recordings, {sum(t[3] for t in table)} of broken machines", flush=True)


def groups(s: np.ndarray, n: int) -> list[np.ndarray]:
    return [s[i:i + n] for i in range(0, len(s) - n + 1, n)]


def one_machine(s: np.ndarray, train: np.ndarray, bad: np.ndarray, target: np.ndarray, rule: SoundRule, rng) -> dict:
    """`s` holds recordings x (alone, voice, other machine) x bands."""
    order = rng.permutation(np.flatnonzero(train & ~target))
    known, n = s[order[:rule.known], 0], rule.together
    healthy, broken = np.r_[order[rule.known:], rng.permutation(np.flatnonzero(~train & ~bad & ~target))], rng.permutation(np.flatnonzero(bad & ~target))
    usual = ear.learn(known, rule)
    over = lambda g: ear.compare(g, usual, rule).times > 1                                       # noqa: E731
    visit = np.arange(len(healthy)) % 4 == 0
    sometimes = lambda k: np.where(visit[:, None], s[healthy, k], s[healthy, 0])                 # noqa: E731
    # Plain loudness, with a limit made in the same way.
    loud, mid = ear.level(known), float(ear.level(known).mean())
    reach = max(abs(p[i:i + n].mean() - np.delete(loud, q).mean()) for q in np.array_split(np.arange(len(loud)), ear.FOLDS) for p in (loud[q],) for i in range(0, len(p) - n + 1, 4))
    louder = lambda g: abs(ear.level(g).mean() - mid) > rule.over * reach                        # noqa: E731
    waits = []
    for g in groups(s[broken, 0], n):
        line = np.r_[s[healthy[:n], 0], g]
        waits.append(next((i for i in range(1, n + 1) if over(line[i:i + n])), n + 1))
    count = lambda test, a: [sum(bool(test(g)) for g in groups(a, n)), len(groups(a, n))]        # noqa: E731
    moved = np.flatnonzero(~bad & target)
    one = [ear.compare(s[i:i + 1, 0], usual, rule).times for i in np.r_[healthy, broken]]
    rank = np.argsort(np.argsort(one)) + 1
    return {"splits": ear.runs_above(known, rule) is not None, "found": count(over, s[broken, 0]), "false": count(over, s[healthy, 0]),
            "voices": count(over, sometimes(1)), "visits": count(over, sometimes(2)), "stays": count(over, s[healthy, 2]),
            "loudness_found": count(louder, s[broken, 0]), "loudness_false": count(louder, s[healthy, 0]),
            "moved": count(over, s[rng.permutation(moved), 0]) if len(moved) else None, "until_noticed": waits,
            "one_recording_auc": round(float((rank[len(healthy):].sum() - len(broken) * (len(broken) + 1) / 2) / (len(healthy) * len(broken))), 3)}


def measure(part: str, folder: Path, rule: SoundRule) -> dict:
    d = np.load(folder / f"{part}.npz")
    each = {}
    for m in sorted(set(d["machine"])):
        k = d["machine"] == m
        each[str(m)] = one_machine(d["s"][k], d["train"][k], d["bad"][k], d["target"][k], rule, np.random.default_rng(3))
    share = lambda key: round(sum(e[key][0] for e in each.values()) / sum(e[key][1] for e in each.values()), 4)            # noqa: E731
    mean = lambda key: round(float(np.mean([e[key][0] / e[key][1] for e in each.values()])), 4)                            # noqa: E731
    total = {"changed_found": mean("found"), "false_change": share("false"), "false_with_voices": share("voices"), "false_with_visits": share("visits"),
             "recordings_until_noticed": float(np.median([w for e in each.values() for w in e["until_noticed"]])),
             "another_machine_stays_on": share("stays"), "loudness_alone_found": mean("loudness_found"), "loudness_alone_false": share("loudness_false"),
             "one_recording_auc": round(float(np.mean([e["one_recording_auc"] for e in each.values()])), 3)}
    other = [e["moved"] for e in each.values() if e["moved"]]
    total["other_surroundings_reported"] = [sum(o[0] for o in other), sum(o[1] for o in other)]
    met = {k: bool(total[k] >= g if k == "changed_found" else total[k] <= g) for k, g in GOALS.items()}
    return {"part": part, "made_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "goals": GOALS, "met": met, "total": total,
            "machines": each, "rule": rule.model_dump(), "recordings": len(d["bad"]), "of_broken_machines": int(d["bad"].sum())}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", nargs="+", help="get dev | dev | get new | new, and the folder")
    *what, folder = p.parse_args().what
    if what[0] == "get":
        get(what[1], Path(folder))
        return
    import yaml
    result = measure(what[0], Path(folder), SoundRule.model_validate(yaml.safe_load(Path("config/sounds.yaml").read_text(encoding="utf-8"))))
    text = json.dumps(result, indent=1)
    print(text)
    if what[0] == "new":
        Path("results/sound.json").write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
