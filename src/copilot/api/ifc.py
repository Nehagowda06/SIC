"""Reads a building model (IFC): its floors, its rooms with their shape, and the equipment in them.

A file from outside can be broken or huge, so reading runs in a process of its own that is stopped after a while:
python -m copilot.api.ifc <file> <plans.yaml>
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from pathlib import Path

from copilot.contracts.plans import BuildingPlan, PlanFloor, PlanOpening, PlanRoom, PlanThing, RoomKinds

MAX_BYTES, SECONDS, MOST_ROOMS, MOST_THINGS = 200 * 1024 * 1024, 300, 3000, 6000
UNREADABLE = "This file could not be read as a building model (IFC)."
# What an element is, by the class of the element or of its type: plain words, and its class in Brick 1.4 (tests/test_plans.py).
THINGS = {
    "AirTerminalBox": ("air box", "Terminal_Unit"), "AirTerminal": ("air outlet", "Air_Diffuser"), "Sensor": ("sensor", "Sensor_Equipment"),
    "UnitaryEquipment": ("air unit", "HVAC_Equipment"), "Boiler": ("boiler", "Boiler"), "Chiller": ("chiller", "Chiller"),
    "Fan": ("fan", "Fan"), "Pump": ("pump", "Pump"), "SpaceHeater": ("radiator", "Radiator"), "Valve": ("valve", "Valve"), "Damper": ("damper", "Damper"),
    "HeatExchanger": ("heat exchanger", "Heat_Exchanger"), "Coil": ("coil", "Coil"), "CoolingTower": ("cooling tower", "Cooling_Tower"),
    "Humidifier": ("humidifier", "Humidifier"), "Compressor": ("compressor", "Compressor"), "Tank": ("tank", "Equipment"),
    "LightFixture": ("light", "Luminaire"), "Lamp": ("light", "Luminaire"), "Outlet": ("socket", "Electrical_Equipment"),
    "SwitchingDevice": ("switch", "Electrical_Equipment"), "ElectricDistributionBoard": ("distribution board", "Electrical_Equipment"),
    "ElectricDistributionPoint": ("distribution board", "Electrical_Equipment"), "ElectricAppliance": ("electric device", "Electrical_Equipment"),
    "Transformer": ("transformer", "Electrical_Equipment"), "SanitaryTerminal": ("sink, bath or toilet", "Equipment"),
    "WasteTerminal": ("drain", "Equipment"), "FireSuppressionTerminal": ("sprinkler", "Fire_Safety_Equipment"), "Alarm": ("alarm", "Fire_Safety_Equipment"),
    "FlowMeter": ("meter", "Meter"), "Controller": ("controller", "Equipment"), "UnitaryControlElement": ("control unit", "Equipment"),
    "Actuator": ("actuator", "Equipment"),
}
NOT_THINGS = ("Segment", "Fitting", "Carrier", "Chamber", "Port", "Insulation", "Silencer")


class BadPlan(ValueError):
    pass


def kind_of_room(name: str, kinds: RoomKinds) -> str:
    text = " ".join(re.findall(r"[^\W\d_]+", name.lower()))
    for kind, words in kinds.words.items():
        if any(re.search(rf"\b{re.escape(w)}\b", text) for w in words):
            return kind
    return "other"


def turn(rings: list, angle: float) -> list:
    c, s = math.cos(angle), math.sin(angle)
    return [[(x * c - y * s, x * s + y * c) for x, y in r] for r in rings]


def main_direction(polygons: list) -> float:
    """The angle by which most of the walls are turned, from -45 to 45 degrees."""
    import numpy as np
    bins = np.zeros(360)
    edges = []
    for p in polygons:
        pts = np.asarray(p.exterior.coords)
        d = np.diff(pts, axis=0)
        long = np.hypot(d[:, 0], d[:, 1])
        angle = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 90
        edges.append((angle, long))
    if not edges:
        return 0.0
    angle, long = (np.concatenate(x) for x in zip(*edges))
    np.add.at(bins, (angle * 4).astype(int) % 360, long)
    best = (np.argmax(bins + np.roll(bins, 1) + np.roll(bins, -1)) + 0.5) / 4
    off = (angle - best + 45) % 90 - 45
    near = np.abs(off) < 1
    best += float(np.average(off[near], weights=long[near])) if long[near].sum() else 0
    return math.radians((best + 45) % 90 - 45)


def neighbours(shapes: dict, wall: float = 0.6, along: float = 0.5) -> dict[str, list[str]]:
    """Rooms that share a stretch of wall. `wall`: how thick a wall between two rooms may be."""
    from shapely import STRtree
    ids, polygons = list(shapes), list(shapes.values())
    found: dict[str, list[str]] = {i: [] for i in ids}
    if len(ids) < 2:
        return found
    wide = [p.buffer(wall / 2, join_style="mitre") for p in polygons]
    tree = STRtree(wide)
    for a, b in zip(*tree.query(wide, predicate="intersects")):
        if a < b:
            shared = wide[a].intersection(wide[b])
            x0, y0, x1, y1 = shared.bounds if not shared.is_empty else (0, 0, 0, 0)
            if max(x1 - x0, y1 - y0) >= along + wall:
                found[ids[a]].append(ids[b])
                found[ids[b]].append(ids[a])
    return found


def rings(polygon) -> list:
    """The parts of a shape as lists of points, without specks and needless corners."""
    out = []
    for part in getattr(polygon, "geoms", [polygon]):
        part = part.simplify(0.02)
        if part.is_empty or part.area < 0.05:
            continue
        holes = [list(h.coords)[:-1] for h in part.interiors if abs(_area(h.coords)) > 0.2]
        out.append([list(part.exterior.coords)[:-1], *holes])
    return out


def _area(points) -> float:
    pts = list(points)
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1])) / 2


def footprint(verts, faces):
    """What the shape covers seen from above: every face that is not a wall."""
    import numpy as np
    import shapely
    v, f = np.asarray(verts).reshape(-1, 3), np.asarray(faces).reshape(-1, 3)
    if not len(f):
        return None
    t = v[f]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    size = np.linalg.norm(n, axis=1)
    flat = (size > 1e-9) & (np.abs(n[:, 2]) > 0.2 * size)
    if not flat.any():
        return None
    # The points are rounded to a tenth of a millimetre, so that neighbouring triangles really touch.
    parts = shapely.make_valid(shapely.polygons(np.round(t[flat][:, :, :2], 4)))
    whole = shapely.union_all(parts, grid_size=1e-4).buffer(0.005, join_style="mitre").buffer(-0.005, join_style="mitre")
    return whole if whole.area > 0.05 else None


def _stated(space, scale: float) -> float | None:
    """The floor area that the program which made the file wrote into it. Areas that Revit measures to the middle of the walls
    ("Area", "GSA BIM Area") are left out: in one test model they were half a wall larger all around."""
    import ifcopenshell.util.element as element
    found = {}
    for values in element.get_psets(space).values():
        for name, value in values.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                found.setdefault(name, float(value))
    for name in ("NetFloorArea", "NetFootprintArea", "GrossFloorArea"):
        if name in found:
            return round(found[name] * scale, 3)
    return None


def _what(e) -> tuple[str, str] | None:
    import ifcopenshell.util.element as element
    names = [e.is_a()] + ([t.is_a()] if (t := element.get_type(e)) else [])
    if any(bad in n for n in names for bad in NOT_THINGS):
        return None
    for n in reversed(names):                 # in older files only the type says what it is
        n = n.removeprefix("Ifc").removesuffix("Type")
        if n in THINGS:
            return THINGS[n]
    return ("equipment", "Equipment")


def _above(e, kind: str):
    """The floor or room that something belongs to."""
    import ifcopenshell.util.element as element
    for _ in range(12):
        e = element.get_container(e, should_get_direct=True) or element.get_aggregate(e)
        if e is None or e.is_a(kind):
            return e
    return None


def _drawn_twice(rooms: list[PlanRoom], outline: dict, high: dict) -> list[tuple[PlanRoom, PlanRoom]]:
    """Pairs with the same shape at the same height, as (the one to keep, the one to drop)."""
    from shapely import STRtree
    drawn = sorted((r for r in rooms if r.room_id in outline), key=lambda r: (len(r.name), r.name))
    shapes, gone, pairs = [outline[r.room_id] for r in drawn], set(), []
    if len(shapes) < 2:
        return []
    for a, b in sorted(zip(*(x.tolist() for x in STRtree(shapes).query(shapes, predicate="intersects")))):
        if a < b and a not in gone and b not in gone:
            both = shapes[a].intersection(shapes[b]).area
            (a0, a1), (b0, b1) = high[drawn[a].room_id], high[drawn[b].room_id]
            if both > 0.9 * max(shapes[a].area, shapes[b].area) and min(a1, b1) - max(a0, b0) > 0.8 * max(a1 - a0, b1 - b0):
                gone.add(b)
                pairs.append((drawn[a], drawn[b]))
    return pairs


def _shapes(model, elements: list):
    import ifcopenshell.geom as geom
    if not elements:
        return
    s = geom.settings()
    s.set("use-world-coords", True)
    it = geom.iterator(s, model, 4, include=elements)
    if it.initialize():
        while True:
            shape = it.get()
            yield shape.guid, shape.geometry.verts, shape.geometry.faces
            if not it.next():
                break


def _read(path: str, kinds: RoomKinds, blind: bool = False) -> BuildingPlan:
    """`blind`: do not look at the room that the file names for a piece of equipment. For tests."""
    import ifcopenshell
    import ifcopenshell.util.unit as unit
    import numpy as np
    from shapely import affinity
    from shapely.geometry import Point

    model = ifcopenshell.open(path)
    spaces, scale = model.by_type("IfcSpace"), unit.calculate_unit_scale(model, "AREAUNIT")
    if not spaces:
        raise BadPlan("This model has no rooms. In the program that made it, turn on rooms (spaces) when saving as IFC.")
    if len(spaces) > MOST_ROOMS:
        raise BadPlan(f"This model has more than {MOST_ROOMS} rooms.")
    made = [a.ApplicationFullName for a in model.by_type("IfcApplication")]
    storeys = sorted(model.by_type("IfcBuildingStorey"), key=lambda s: s.Elevation or 0)
    floors = {s.GlobalId: PlanFloor(floor_id=s.GlobalId, name=s.LongName or s.Name or f"Floor {i}") for i, s in enumerate(storeys, 1)}
    loose = PlanFloor(floor_id="no-floor", name="No floor named")

    outline, high = {}, {}
    for guid, v, f in _shapes(model, list(spaces)):
        p = footprint(v, f)
        if p is not None:
            outline[guid], z = p, np.asarray(v)[2::3]
            high[guid] = (z.min(), z.max())
    floor_of = {}
    for s in spaces:
        up = _above(s, "IfcBuildingStorey")
        floor = floors.get(up.GlobalId, loose) if up else loose
        floor_of[s.GlobalId] = floor
        label = " ".join((s.LongName or "").split()) or " ".join((s.Name or "").split())
        floor.rooms.append(PlanRoom(room_id=s.GlobalId, name=label[:120], kind=kind_of_room(label, kinds), stated_m2=_stated(s, scale)))

    for floor in (*floors.values(), loose):
        for keep, drop in _drawn_twice(floor.rooms, outline, high):
            keep.twins.append(drop.room_id)
            floor.rooms.remove(drop)
            del outline[drop.room_id]
    twin_of = {t: r.room_id for f in (*floors.values(), loose) for r in f.rooms for t in r.twins}

    found = [(e, w) for e in model.by_type("IfcDistributionElement") if (w := _what(e))]
    left_out = max(0, len(found) - MOST_THINGS)
    found = found[:MOST_THINGS]
    holes = [*model.by_type("IfcDoor"), *model.by_type("IfcWindow")]
    boxes = {g: (np.min(p, axis=0), np.max(p, axis=0)) for g, v, _ in _shapes(model, [e for e, _ in found] + holes)
             if len(p := np.asarray(v).reshape(-1, 3))}

    # Turned so that most walls run along the page, moved to the corner, and y flipped: a page is read from the top.
    turned = -main_direction([q for p in outline.values() for q in getattr(p, "geoms", [p])])
    flat = {g: affinity.scale(affinity.rotate(p, turned, origin=(0, 0), use_radians=True), 1, -1, origin=(0, 0)) for g, p in outline.items()}
    x0 = min((p.bounds[0] for p in flat.values()), default=0)
    y0 = min((p.bounds[1] for p in flat.values()), default=0)
    flat = {g: affinity.translate(p, -x0, -y0) for g, p in flat.items()}

    def on_page(x: float, y: float) -> tuple[float, float]:
        c, s = math.cos(turned), math.sin(turned)
        return x * c - y * s - x0, -(x * s + y * c) - y0

    for floor in (*floors.values(), loose):
        here = {r.room_id: flat[r.room_id] for r in floor.rooms if r.room_id in flat}
        near = neighbours(here)
        for r in floor.rooms:
            if r.room_id in flat:
                r.shape = [[[(round(x, 3), round(y, 3)) for x, y in ring] for ring in part] for part in rings(flat[r.room_id])]
                r.area_m2, r.next_to = round(flat[r.room_id].area, 2), near[r.room_id]
        floor.rooms.sort(key=lambda r: r.name)

    def place(box) -> str | None:
        """The room it stands in, or whose wall it hangs on."""
        x, y = on_page(*((box[0] + box[1]) / 2)[:2])
        z, best = (box[0][2] + box[1][2]) / 2, (0.5, 0.0, None)
        for g, p in flat.items():
            if high[g][0] - 0.3 <= z <= high[g][1] + 0.6:
                bx = p.bounds
                if bx[0] - 0.5 <= x <= bx[2] + 0.5 and bx[1] - 0.5 <= y <= bx[3] + 0.5:
                    # Inside counts more than near, and at its own height more than just above it (over a hanging ceiling).
                    far = p.distance(Point(x, y)) + 0.2 * max(0, high[g][0] - z, z - high[g][1])
                    # Some plans also draw the whole floor as one room. The smallest one is what people mean.
                    best = min(best, (round(far, 1), p.area, g)) if far < 0.5 else best
        return best[2]

    for e, (kind, brick) in found:
        said, box = None if blind else _above(e, "IfcSpace"), boxes.get(e.GlobalId)
        room = twin_of.get(said.GlobalId, said.GlobalId) if said else place(box) if box is not None else None
        up = _above(e, "IfcBuildingStorey")
        floor = floor_of.get(room) or (floors.get(up.GlobalId, loose) if up else loose)
        x, y = on_page(*((box[0] + box[1]) / 2)[:2]) if box is not None else (None, None)
        floor.things.append(PlanThing(thing_id=e.GlobalId, name=(e.Name or kind)[:160], kind=kind, brick=brick, room_id=room,
                                      said_by="plan" if said else "place" if room else None,
                                      x=None if x is None else round(x, 2), y=None if y is None else round(y, 2)))
    for e in holes:
        up, box = _above(e, "IfcBuildingStorey"), boxes.get(e.GlobalId)
        if up is not None and box is not None and up.GlobalId in floors:
            a, b = on_page(*box[0][:2]), on_page(*box[1][:2])
            (l, r), (t, d) = sorted((a[0], b[0])), sorted((a[1], b[1]))
            mx, my = (l + r) / 2, (t + d) / 2
            line = (l, my, r, my) if r - l > d - t else (mx, t, mx, d)
            floors[up.GlobalId].openings.append(PlanOpening(kind="door" if e.is_a("IfcDoor") else "window", line=tuple(round(v, 2) for v in line)))
    all_floors = [f for f in (*floors.values(), loose) if f.rooms or f.things]
    plan = BuildingPlan(source="ifc", made_with=made[0][:120] if made and made[0] else None, floors=all_floors)
    number = {x.GlobalId: " ".join((x.Name or "").split()) for x in spaces}
    for r in (r for f in all_floors for r in f.rooms):          # "Living Room, B102": two flats can have the same names
        if (extra := number[r.room_id]) and extra.lower() not in r.name.lower():
            r.name = f"{r.name}, {extra}"[:120] if r.name else extra[:120]
    plan.notes = check(plan)
    if left_out:
        plan.notes.append(f"{left_out} more pieces of equipment were left out: the app keeps {MOST_THINGS}.")
    return plan


def check(plan: BuildingPlan) -> list[str]:
    """What is odd about this plan. A person reads it before the plan is used."""
    rooms = [r for f in plan.floors for r in f.rooms]
    notes = []

    def say(n: int, one: str, many: str) -> None:
        if n:
            notes.append(one if n == 1 else many.format(n=n))

    say(sum(not r.shape for r in rooms), "1 room is named but not drawn.", "{n} rooms are named but not drawn.")
    say(sum(not r.name for r in rooms), "1 room has no name.", "{n} rooms have no name.")
    say(sum(len(r.twins) for r in rooms), "1 room was drawn twice and is shown once.", "{n} rooms were drawn twice and are shown once.")
    off = [r for r in rooms if r.area_m2 and r.stated_m2 and abs(r.area_m2 / r.stated_m2 - 1) > 0.1]
    say(len(off), "1 room is drawn more than 10% larger or smaller than the file says.",
        "{n} rooms are drawn more than 10% larger or smaller than the file says.")
    say(overlaps(plan), "2 rooms on one floor cover the same place.", "{n} pairs of rooms on one floor cover the same place.")
    say(sum(t.room_id is None for f in plan.floors for t in f.things), "1 piece of equipment is in no room.", "{n} pieces of equipment are in no room.")
    return notes


def overlaps(plan: BuildingPlan) -> int:
    from shapely import STRtree
    n = 0
    for f in plan.floors:
        shapes = [polygon(r) for r in f.rooms if r.shape]
        if len(shapes) > 1:
            for a, b in zip(*STRtree(shapes).query(shapes, predicate="intersects")):
                n += bool(a < b and shapes[a].intersection(shapes[b]).area > 0.2 * min(shapes[a].area, shapes[b].area))
    return n


def polygon(room: PlanRoom):
    from shapely.geometry import MultiPolygon, Polygon
    return MultiPolygon([Polygon(p[0], p[1:]) for p in room.shape]).buffer(0)


def read_ifc(path: Path, words: Path) -> BuildingPlan:
    """Raises BadPlan with a sentence for people."""
    if path.stat().st_size > MAX_BYTES:
        raise BadPlan(f"The file is larger than {MAX_BYTES // 1024 // 1024} MB.")
    try:
        done = subprocess.run([sys.executable, "-m", "copilot.api.ifc", str(path), str(words)], capture_output=True, timeout=SECONDS)
        got = json.loads(done.stdout) if done.returncode == 0 else {"error": UNREADABLE}
    except subprocess.TimeoutExpired:
        raise BadPlan("Reading this model took too long.") from None
    except ValueError:
        raise BadPlan(UNREADABLE) from None
    if "error" in got:
        raise BadPlan(got["error"])
    return BuildingPlan.model_validate(got)


if __name__ == "__main__":
    import os

    import yaml
    real = os.dup(1)                 # the reader's library may print, and only our answer may go out
    os.dup2(2, 1)
    try:
        answer = _read(sys.argv[1], RoomKinds.model_validate(yaml.safe_load(Path(sys.argv[2]).read_text(encoding="utf-8")))).model_dump_json()
    except BadPlan as problem:
        answer = json.dumps({"error": str(problem)})
    except Exception as problem:
        print(repr(problem), file=sys.stderr)
        answer = json.dumps({"error": UNREADABLE})
    with os.fdopen(real, "wb") as out:
        out.write(answer.encode())
