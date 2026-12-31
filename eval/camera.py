"""How well do the cameras notice what changed, and do they keep pictures of people? On public pictures and clips.

    python -m eval.camera dev data/research/camera      the part that the limits were chosen on. Never report it
    python -m eval.camera new data/research/camera      the sealed part, seen since 2027-01-01. Writes results/camera.json

Three collections, for tests only and not in the repository:
- Rooms: Murmann and others, 2019, "A Dataset of Multi-Illumination Images in the Wild" (CC BY). Photographs of real places, each in
  different light, with an unmoved camera. Split by where they were taken, so no building is in both parts.
- Things and people: cut out of COCO val2017 (annotations CC BY 4.0, each photograph with its own licence). WE put them into the rooms,
  a tenth to a third of the picture high, in the brightness of the place. Different ones in both parts.
- Clips: CAVIAR (CC BY-SA), acted scenes from fixed cameras with the place of each person marked by hand.
  dev: the hall in Grenoble. new: the shopping centre in Lisbon.
The harm to a camera (covered, blurred, turned, dark) is added by software. There is no recording of a whole day, so false changes
per day are not known. No camera of ours was used.
"""

from __future__ import annotations

import argparse
import json
import random
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from copilot.api.cameras import Known, cut, judge
from copilot.api.eyes import Eyes, eye_folder
from copilot.contracts.camera import Spot
from copilot.policy import load_cameras
from copilot.quality import view as look

GOALS = {                        # written down before the sealed part was opened
    "change_found": 0.90,        # things that were added or taken away, with three known pictures of the place
    "false_change": 0.10,        # at most: places where only the light is new
    "camera_harm_found": 0.95,
    "kept_with_person": 0.0,     # still pictures in which somebody stays, and which would be kept
    "name_right": 0.90,          # when the picture model names a thing
}
KINDS = ["bag", "furniture", "bicycle", "plant", "other"]
HARM = ["covered", "blurred", "turned", "dark"]
STAYS = 7                        # of 12 frames: then somebody is in the middle value of these points


def film(picture: np.ndarray, r: np.random.Generator, n: int = 12) -> list[np.ndarray]:
    return [np.clip(picture + r.normal(0, 1.5, picture.shape), 0, 255).astype(np.uint8) for _ in range(n)]


def put_in(picture: np.ndarray, thing: Path, rnd: random.Random) -> tuple[np.ndarray, Spot]:
    """The cut-out in the lower two thirds of the picture, as bright as the place where it stands."""
    high, wide = picture.shape[:2]
    o = cv2.imread(str(thing), cv2.IMREAD_UNCHANGED)
    s = min(rnd.uniform(0.10, 0.30) * high / o.shape[0], 0.35 * wide / o.shape[1])
    o = cv2.resize(o, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    h, w = o.shape[:2]
    y, x = rnd.randint(int(0.35 * high), high - h - 4), rnd.randint(4, wide - w - 4)
    mask, place, own = cv2.GaussianBlur(o[..., 3].astype(np.float32) / 255, (3, 3), 0)[..., None], picture[y:y + h, x:x + w].astype(np.float32), o[..., :3].astype(np.float32)
    bright = np.clip(place.mean() / max(1.0, own[o[..., 3] > 127].mean()), 0.35, 2.2)
    out = picture.copy()
    out[y:y + h, x:x + w] = np.clip(place * (1 - mask) + np.clip(own * bright, 0, 255) * mask, 0, 255)
    return out, Spot(x=x / wide, y=y / high, width=w / wide, height=h / high, apart=1)


def harm(picture: np.ndarray, kind: str, rnd: random.Random, r: np.random.Generator) -> np.ndarray:
    high, wide = picture.shape[:2]
    if kind == "covered":
        return np.clip(np.full(picture.shape, rnd.uniform(40, 200)) + r.normal(0, 3, picture.shape), 0, 255).astype(np.uint8)
    if kind == "blurred":
        return cv2.GaussianBlur(picture, (0, 0), rnd.uniform(4, 9))
    if kind == "dark":
        return (picture * 0.05).astype(np.uint8)
    side, up = rnd.uniform(0.12, 0.30) * rnd.choice((-1, 1)), rnd.uniform(-0.1, 0.1)
    return cv2.warpAffine(picture, np.float32([[1, 0, side * wide], [0, 1, up * high]]), (wide, high), borderMode=cv2.BORDER_REFLECT)


def plain(now: np.ndarray, known: list[np.ndarray]) -> np.ndarray:
    """What a simple motion detector does: the difference in brightness, after both pictures were made equally bright."""
    small = lambda p: cv2.GaussianBlur(cv2.cvtColor(cv2.resize(p, (504, 378), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32), (9, 9), 0)  # noqa: E731
    a = small(now)
    d = [np.abs(a - small(k) * a.mean() / max(1.0, small(k).mean())) / 255 for k in known]
    return cv2.resize(np.min(d, axis=0), (68, 50), interpolation=cv2.INTER_AREA)


def rooms(part: str, folder: Path, eyes: Eyes, rules) -> dict:
    rnd, r, rule = random.Random(f"{part}-7"), np.random.default_rng(7), rules.view
    things: dict[str, list[Path]] = {}
    for t in sorted((folder / "things" / part).glob("*.png")):
        things.setdefault(t.name.split("-")[0], []).append(t)
    rows = []
    for n, scene in enumerate(sorted(p for p in (folder / "rooms" / part).iterdir() if len(list(p.glob("*.jpg"))) == 5)):
        pictures = [cv2.resize(cv2.imread(str(p)), (960, 640), interpolation=cv2.INTER_AREA) for p in sorted(scene.glob("*.jpg"))]
        rnd.shuffle(pictures)
        now, kind = pictures[0], KINDS[n % len(KINDS)]
        known = [Known(p, eyes.values(p), look.sharpness(p)) for p in pictures[1:4]]
        added, spot = put_in(now, rnd.choice(things[kind]), rnd)
        # The same thing at the same place in all known pictures, and gone now.
        t, seed, before = rnd.choice(things[kind]), rnd.random(), []
        for p in pictures[1:4]:
            q, gone_spot = put_in(p, t, random.Random(seed))
            before.append(Known(q, eyes.values(q), look.sharpness(q)))
        values = {"empty": eyes.values(now), "added": eyes.values(added)}
        row = {"scene": scene.name, "kind": kind}
        for many in (1, 3):
            for what, v, k, at in (("empty", "empty", known, None), ("added", "added", known, spot), ("gone", "empty", before, gone_spot)):
                found = look.spots(look.difference(values[v], [x.values for x in k[:many]]), rule)
                row[f"{what}_{many}"] = bool(found) if at is None else any(look.same_place(f, at) for f in found)
                if many == 3 and at is not None:
                    hit = next((f for f in found if look.same_place(f, at)), None)
                    pair = (k[0].picture, now if what == "gone" else added)
                    named = eyes.name(cut(pair[0], hit), cut(pair[1], hit), rules) if hit else None
                    row[f"name_{what}"] = None if not hit else {"named": named is not None, "thing": bool(named and named.thing == kind), "way": bool(named and named.way == ("gone" if what == "gone" else "new"))}
            p0, p1 = plain(now, [x.picture for x in known[:many]]), plain(added, [x.picture for x in known[:many]])
            y, x = int((spot.y + spot.height / 2) * 50), int((spot.x + spot.width / 2) * 68)
            row[f"plain_{many}"] = (float(p0.max()), float(p1[max(0, y - 3):y + 4, max(0, x - 3):x + 4].max()))
        for kind_ in HARM:
            row[kind_] = judge(film(harm(now, kind_, rnd, r), r), known, eyes, rule).sight != "fine"
        row["harm_false"] = look.sight(now, float(np.median([k.sharpness for k in known])), look.difference(values["empty"], [k.values for k in known]), rule) != "fine"
        # Somebody who does not move at all, so only the network can help. And the same place without anybody.
        someone, _ = put_in(now, rnd.choice(things["person"]), rnd)
        row["person_seen"], row["nobody_waits"] = bool(eyes.people(someone, rule.person)), bool(eyes.people(now, rule.person))
        rows.append(row)
        if n % 20 == 19:
            print(f"  {n + 1} rooms", flush=True)
    share = lambda key: float(np.mean([x[key] for x in rows]))  # noqa: E731
    names = [x[k] for x in rows for k in ("name_added", "name_gone") if x[k]]
    said = [x for x in names if x["named"]]
    out = {"rooms": len(rows), "places": len({x["scene"].split("_")[0] for x in rows})}
    for many in (1, 3):
        empty, there = np.array([x[f"plain_{many}"] for x in rows]).T
        limit = np.quantile(empty, 1 - share(f"empty_{many}"))             # the simple way, set so that it is wrong as often as ours
        out[f"with_{many}_known"] = {"added_found": share(f"added_{many}"), "gone_found": share(f"gone_{many}"), "false_change": share(f"empty_{many}"),
                                     "plain_difference_found": float((there > limit).mean())}
    return out | {
        "harm_found": {k: share(k) for k in HARM}, "harm_false": share("harm_false"),
        "still_person_seen": share("person_seen"), "empty_room_waits": share("nobody_waits"),
        "names": {"changes": len(names), "named": len(said), "thing_right": sum(x["thing"] for x in said), "way_right": sum(x["way"] for x in said),
                  "both_right": sum(x["thing"] and x["way"] for x in said)}}


def clips(part: str, folder: Path, eyes: Eyes, rules) -> dict:
    """Still pictures of 12 seconds from real scenes. Is one ever kept in which somebody stays?"""
    rule, rows, took = rules.view, [], []
    for clip in sorted((folder / "clips" / part).glob("*.mpg")):
        marked = next(iter(sorted((folder / "gt" / part).glob(f"{clip.stem}-*.xml"))), None)
        if marked is None:
            continue
        people = {int(f.get("number")): [tuple(float(b.get(k)) for k in ("xc", "yc", "w", "h")) for b in f.iter("box")] for f in ET.parse(marked).getroot().iter("frame")}
        reader, frames, n = cv2.VideoCapture(str(clip)), [], 0
        while (got := reader.read())[0]:
            if n % 25 == 0:
                frames.append((n, got[1]))
            n += 1
        reader.release()
        for a in range(0, len(frames) - rule.frames + 1, rule.frames // 2):
            part_ = frames[a:a + rule.frames]
            began = time.perf_counter()
            r = judge([p for _, p in part_], [], eyes, rule)
            took.append(time.perf_counter() - began)
            here = [b for i, _ in part_ for b in people.get(i, []) if b[2] > 5]
            # Somebody stays: the middle of a marked person lies within half a body of one place in most of the frames.
            stays = any(sum(any(abs(b[0] - c[0]) < c[2] / 2 and abs(b[1] - c[1]) < c[3] / 2 for b in people.get(i, []) if b[2] > 5) for i, _ in part_) >= STAYS for c in here)
            rows.append({"clip": clip.stem, "stays": stays, "anybody": bool(here), "kept": r.picture is not None})
    stays, others = [x for x in rows if x["stays"]], [x for x in rows if not x["stays"]]
    return {"clips": len({x["clip"] for x in rows}), "still_pictures": len(rows), "somebody_stays": len(stays), "kept_with_person": sum(x["kept"] for x in stays),
            "nobody_stays": len(others), "of_those_usable": sum(x["kept"] for x in others), "seconds_for_one": round(float(np.median(took)), 2),
            "kept_with_person_in": sorted({x["clip"] for x in stays if x["kept"]})}


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m eval.camera", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("part", choices=["dev", "new"])
    p.add_argument("folder", type=Path)
    args = p.parse_args()
    cv2.setRNGSeed(1)
    rules, eyes = load_cameras(), Eyes(eye_folder())
    out = {"part": args.part, "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "goals": GOALS,
           "clips": clips(args.part, args.folder, eyes, rules), "rooms": rooms(args.part, args.folder, eyes, rules)}
    r, c = out["rooms"], out["clips"]
    three, n = r["with_3_known"], r["names"]
    out["results"] = {"change_found": (three["added_found"] + three["gone_found"]) / 2, "false_change": three["false_change"], "camera_harm_found": float(np.mean(list(r["harm_found"].values()))),
                      "kept_with_person": c["kept_with_person"] / max(1, c["somebody_stays"]), "name_right": n["both_right"] / max(1, n["named"])}
    out["met"] = {k: v <= GOALS[k] if k in ("false_change", "kept_with_person") else v >= GOALS[k] for k, v in out["results"].items()}
    print(json.dumps(out, indent=1))
    if args.part == "new":
        Path("results/camera.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
