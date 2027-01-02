"""Does the app read a building plan correctly? Tested on public building models and floor plans.

    python -m eval.plans ifc dev|new <folder>        models of buildings (IFC-Bench), split by project in <folder>/split.json
    python -m eval.plans picture dev|new <folder>    pictures of floor plans (CubiCasa5K, corrected rooms from "skv4"), <folder>/<dev|new>.json

`dev` was used to write the reader, so it is never a result. `new` stays closed until the code is committed.
The answers come from the files: the floor area and the room of each piece of equipment that the drawing program wrote down.
For pictures, one tap is made in the innermost point of each known room, and the drawn shape is compared with the known one. A room is found when
what both cover is at least 70% of what either covers. The test picks the tap, so a person who taps near a wall may do worse.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import yaml

from copilot.api.ifc import BadPlan, RoomKinds, _read

ROOT = Path(__file__).parents[1]
KINDS = RoomKinds.model_validate(yaml.safe_load((ROOT / "config" / "plans.yaml").read_text(encoding="utf-8")))
# Set on 2026-12-31, before the first look at `new`.
GOALS = {"rooms_right": 0.95, "equipment_in_the_right_room": 0.95, "picture_rooms_found": 0.95}


def one_model(path: str) -> dict:
    """One file, compared with what the file itself says. The rooms are counted in its text, without the reader's library."""
    import ifcopenshell
    import ifcopenshell.util.element as element
    text = Path(path).read_text(encoding="latin-1")
    out = {"rooms_in_file": len(re.findall(r"=\s*IFCSPACE\s*\(", text, re.IGNORECASE)), "size_mb": round(len(text) / 1e6, 1)}
    del text
    start = time.monotonic()
    try:
        plan = _read(path, KINDS, blind=True)
    except BadPlan as e:
        return out | {"refused": str(e)}
    except Exception as e:
        return out | {"failed": repr(e)[:200]}
    out["seconds"] = round(time.monotonic() - start, 1)
    rooms = [r for f in plan.floors for r in f.rooms]
    told = [r for r in rooms if r.stated_m2]
    out |= {"rooms": len(rooms) + sum(len(r.twins) for r in rooms), "drawn_twice": sum(len(r.twins) for r in rooms), "drawn": sum(bool(r.shape) * (1 + len(r.twins)) for r in rooms), "area_told": len(told),
            "area_right": sum(r.area_m2 is not None and abs(r.area_m2 / r.stated_m2 - 1) <= 0.05 for r in told),
            "worst": [[r.name, r.area_m2, r.stated_m2] for r in told if r.area_m2 is None or abs(r.area_m2 / r.stated_m2 - 1) > 0.05][:6]}
    twin = {t: r.room_id for r in rooms for t in r.twins}
    model, kinds = ifcopenshell.open(path), Counter()
    right = known = 0
    wrong = []
    for t in (t for f in plan.floors for t in f.things):
        kinds[t.kind] += 1
        at = element.get_container(model.by_guid(t.thing_id))
        if at is not None and at.is_a("IfcSpace"):
            known += 1
            home = twin.get(at.GlobalId, at.GlobalId)
            right += t.room_id == home
            if t.room_id != home and len(wrong) < 6:
                wrong.append([t.kind, t.name[:40], next((r.name for r in rooms if r.room_id == t.room_id), None), at.LongName or at.Name])
    return out | {"things": sum(kinds.values()), "kinds": dict(kinds.most_common(8)), "room_told": known, "room_right": right, "wrong_room": wrong, "notes": plan.notes}


def models(which: str, folder: Path) -> dict:
    files = [str(f) for p in json.loads((folder / "split.json").read_text())[which] for f in sorted((folder / "pool" / p).glob("*.ifc"))]
    with ProcessPoolExecutor(3) as pool:
        rows = {"/".join(Path(f).parts[-2:]): r for f, r in zip(files, pool.map(one_model, files))}
    for name, r in rows.items():
        print(name, json.dumps(r, ensure_ascii=False), flush=True)
    have = [r for r in rows.values() if r["rooms_in_file"]]
    add = lambda key: sum(r.get(key, 0) for r in have)
    share = lambda a, b: round(a / b, 4) if b else None
    per = [r["area_right"] / r["area_told"] for r in have if r.get("area_told")]
    return {"projects": len({n.split("/")[0] for n in rows}), "files": len(rows), "files_with_rooms": len(have), "files_read": sum("rooms" in r for r in have),
            "refused_without_rooms": sum("refused" in r for r in rows.values() if not r["rooms_in_file"]), "files_without_rooms": len(rows) - len(have),
            "rooms_in_files": add("rooms_in_file"), "rooms_drawn": add("drawn"), "rooms_with_a_stated_area": add("area_told"), "area_within_5_percent": add("area_right"),
            "rooms_right": share(add("area_right"), add("area_told")), "rooms_right_mean_of_files": round(sum(per) / len(per), 4) if per else None,
            "equipment": add("things"), "equipment_with_a_stated_room": add("room_told"), "equipment_in_the_right_room": share(add("room_right"), add("room_told")),
            "seconds_longest": max((r.get("seconds", 0) for r in rows.values()), default=0),
            "files_detail": {n: {k: v for k, v in r.items() if k not in ("worst", "wrong_room", "notes", "kinds")} for n, r in rows.items()}}


def one_picture(job: tuple[dict, str]) -> dict:
    import cv2
    import numpy as np
    from shapely.geometry import Polygon

    from copilot.api.sketch import outlines, tidy_picture
    known, folder = job
    data = (Path(folder) / "img" / f"{known['id']}.png").read_bytes()
    png, wide, high = tidy_picture(data)
    s = wide / cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR).shape[1]
    rooms = [p for r in known["rooms"] if (p := Polygon([(x * s, y * s) for x, y in r["polygon"]]).buffer(0)).area > 0.0015 * wide * high]
    taps = []
    for p in rooms:
        mask = np.zeros((high + 2, wide + 2), np.uint8)
        part = max(getattr(p, "geoms", [p]), key=lambda q: q.area)
        cv2.fillPoly(mask, [np.round(np.array(part.exterior.coords) + 1).astype(np.int32)], 1)
        mask[[0, -1]] = mask[:, [0, -1]] = 0
        x, y = cv2.minMaxLoc(cv2.distanceTransform(mask, cv2.DIST_L2, 5))[3]
        taps.append((x - 1.0, y - 1.0))
    start = time.monotonic()
    got = [Polygon(o).buffer(0) if len(o) > 2 else Polygon() for o in outlines(png, taps)]
    seconds = time.monotonic() - start
    return {"iou": [a.intersection(b).area / a.union(b).area for a, b in zip(rooms, got)], "seconds": seconds}


def pictures(which: str, folder: Path) -> dict:
    import random
    known = json.loads((folder / f"{which}.json").read_text())
    with ProcessPoolExecutor(6) as pool:
        rows = list(pool.map(one_picture, [(k, str(folder)) for k in known], chunksize=4))
    every = [v for r in rows for v in r["iou"]]
    share = lambda rs, least: sum(v >= least for r in rs for v in r["iou"]) / sum(len(r["iou"]) for r in rs)
    rng = random.Random(1)
    again = sorted(share(rng.choices(rows, k=len(rows)), 0.7) for _ in range(2000))
    return {"pictures": len(rows), "rooms": len(every), "picture_rooms_found": round(share(rows, 0.7), 4), "interval_95": [round(again[50], 4), round(again[1949], 4)],
            "nearly_exact_0.9": round(share(rows, 0.9), 4), "pictures_with_every_room_found": sum(all(v >= 0.7 for v in r["iou"]) for r in rows),
            "seconds_median": round(sorted(r["seconds"] for r in rows)[len(rows) // 2], 2)}


def main() -> None:
    what, which, folder = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    result = {"ifc": models, "picture": pictures}[what](which, folder)
    print(json.dumps(result, indent=1, ensure_ascii=False))
    if which == "new":
        path = ROOT / "results" / "plans.json"
        before = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"goals": GOALS}
        path.write_text(json.dumps(before | {what: result}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
