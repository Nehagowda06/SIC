"""Rooms from a picture of a floor plan. A person taps once in each room and says how long one line is. The app follows the walls.

How it works: long straight dark lines count as walls, thick ones more than thin ones, and gaps as wide as a door are closed a
little. Then every tapped room, and the outside, grows until it meets another one, over the lowest walls first (a watershed).
It is wrong for about a third of the rooms (results/plans.json), so a person can draw a room as a box instead, and looks at
everything before the plan is used.
"""

from __future__ import annotations

import heapq
import io

from copilot.contracts.plans import BuildingPlan, PictureRooms, PlanFloor, PlanRoom, RoomKinds

from .ifc import BadPlan, check, kind_of_room, neighbours, polygon

SIDE = 1000                      # pictures are kept with this many pixels on the long side
SMALL = 360                      # and rooms are looked for in a smaller one
LINE, HATCH, GAP = 40, 6, 90     # pixels at SIDE: a straight line, the space between the strokes of a filled wall, a door
THIN, THICK, CLOSED = 40, 100, 40


def tidy_picture(data: bytes) -> tuple[bytes, int, int]:
    """The picture as a small PNG without anything else in the file."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as im:
            if im.width * im.height > 60_000_000:
                raise BadPlan("This picture has more than 60 million pixels.")
            im = ImageOps.exif_transpose(im).convert("RGBA")
            page = Image.new("RGBA", im.size, "white")
            page.alpha_composite(im)
            im = page.convert("RGB")
            scale = SIDE / max(im.size)
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.BOX if scale < 1 else Image.Resampling.BICUBIC)
            if min(im.size) < 100:
                raise BadPlan("This picture is too narrow for a floor plan.")
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError) as e:
        raise e if isinstance(e, BadPlan) else BadPlan("This picture could not be read.") from None
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue(), im.width, im.height


def _relief(im):
    """How hard it is to pass each point: high on walls, low in the middle of a room. And the scale of the result."""
    import cv2
    import numpy as np
    box = lambda h, w: np.ones((h, w), np.uint8)
    opened = lambda x, h, w: cv2.morphologyEx(x, cv2.MORPH_OPEN, box(h, w))
    closed = lambda x, h, w: cv2.morphologyEx(x, cv2.MORPH_CLOSE, box(h, w))
    grey = np.minimum(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), im.min(axis=2) // 2 + cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) // 2)      # strong colours count as dark
    level, _ = cv2.threshold(grey, 0, 255, cv2.THRESH_OTSU)
    ink = (grey <= min(level, 169)).astype(np.uint8)        # `<=`: in pure black and white the level is black itself
    line = opened(ink, 1, LINE) | opened(ink, LINE, 1)
    filled, thick = closed(ink, HATCH, HATCH), np.zeros(ink.shape, np.float32)
    for t in (4, 6, 8, 11):
        o = opened(filled, t, t)
        thick += (opened(o, 1, 3 * t) | opened(o, 3 * t, 1)).astype(np.float32) / 4
    walls = opened(closed(ink, 3, 3), 4, 4)
    pad = lambda x: cv2.copyMakeBorder(x, GAP, GAP, GAP, GAP, cv2.BORDER_CONSTANT)
    doors = (closed(pad(opened(walls, 1, 16)), 1, GAP) | closed(pad(opened(walls, 16, 1)), GAP, 1))[GAP:-GAP, GAP:-GAP]
    s = SMALL / max(ink.shape)
    small = lambda x: cv2.dilate(cv2.resize(x.astype(np.float32), None, fx=s, fy=s, interpolation=cv2.INTER_AREA), box(2, 2))
    line, thick, doors = small(line), small(thick), small(doors)
    far = lambda free: np.minimum(cv2.distanceTransform(free.astype(np.uint8), cv2.DIST_L2, 5), SMALL)
    return THIN * line + THICK * thick + CLOSED * doors - (far((thick < 0.3) & (line < 0.5)) + far(thick < 0.3)) / 2, s


def _grow(relief, taps: list[tuple[float, float]]):
    """Which tap each point belongs to, counted from 2. 1 is the outside."""
    import numpy as np
    high, wide = relief.shape
    cost, label, queue, n = relief.tolist(), [[0] * wide for _ in range(high)], [], 0

    def take(y: int, x: int, level: float, k: int) -> None:
        nonlocal n
        label[y][x], n = k, n + 1
        heapq.heappush(queue, (max(level, cost[y][x]), n, y, x))

    for k, (x, y) in enumerate(taps, 2):
        x, y = min(wide - 1, max(0, int(x))), min(high - 1, max(0, int(y)))
        for yy in range(max(0, y - 2), min(high, y + 3)):
            for xx in range(max(0, x - 2), min(wide, x + 3)):
                take(yy, xx, -1e9, k)
    for y, x in [(y, x) for x in range(wide) for y in (0, high - 1)] + [(y, x) for y in range(high) for x in (0, wide - 1)]:
        if not label[y][x]:
            take(y, x, -1e9, 1)
    while queue:
        level, _, y, x = heapq.heappop(queue)
        for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= yy < high and 0 <= xx < wide and not label[yy][xx]:
                take(yy, xx, level, label[y][x])
    return np.array(label)


def outlines(png: bytes, taps: list[tuple[float, float]]) -> list[list[tuple[float, float]]]:
    """One outline for each tap, in pixels of the picture. Empty where nothing was found."""
    import cv2
    import numpy as np
    im = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    relief, s = _relief(im)
    label = _grow(relief, [(x * s, y * s) for x, y in taps])
    out = []
    for k in range(2, len(taps) + 2):
        found, _ = cv2.findContours((label == k).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not found:
            out.append([])
            continue
        points = cv2.approxPolyDP(max(found, key=cv2.contourArea), 2.0, True)[:, 0, :]
        out.append([((float(x) + 0.5) / s, (float(y) + 0.5) / s) for x, y in _straight(points.astype(float))] if len(points) > 2 else [])
    return out


def _straight(points):
    """Sides that are nearly level or nearly upright become so."""
    import numpy as np
    p = points.copy()
    for i in range(len(p)):
        j = (i + 1) % len(p)
        d = np.abs(p[j] - p[i])
        if d.max() > 0 and d.min() <= 0.12 * d.max() + 1:
            axis = int(d.argmin())
            p[i][axis] = p[j][axis] = (p[i][axis] + p[j][axis]) / 2
    return p


def draw(png: bytes, asked: PictureRooms, kinds: RoomKinds, name: str) -> BuildingPlan:
    """The plan that these taps and boxes give."""
    from shapely.geometry import Polygon
    x0, y0, x1, y1 = asked.line
    pixels = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
    if pixels < 20:
        raise BadPlan("Draw a longer line for the length you know.")
    scale = asked.metres / pixels
    taps = [r.tap for r in asked.rooms if r.box is None]
    if any(t is None for t in taps):
        raise BadPlan("Tap in each room, or draw it as a box.")
    traced = iter(outlines(png, taps) if taps else [])
    rooms, shapes = [], {}
    for n, r in enumerate(asked.rooms, 1):
        if r.box is not None:
            (a, b), (c, d) = sorted((r.box[0], r.box[2])), sorted((r.box[1], r.box[3]))
            points = [(a, c), (b, c), (b, d), (a, d)]
        else:
            points = next(traced)
        room = PlanRoom(room_id=f"room-{n}", name=" ".join(r.name.split()), kind=kind_of_room(r.name, kinds))
        shape = Polygon([(x * scale, y * scale) for x, y in points]).buffer(0) if len(points) > 2 else Polygon()
        shape = max(getattr(shape, "geoms", [shape]), key=lambda p: p.area)
        if shape.area >= 0.05:
            room.shape = [[[(round(x, 3), round(y, 3)) for x, y in list(shape.exterior.coords)[:-1]]]]
            room.area_m2 = round(shape.area, 2)
            shapes[room.room_id] = polygon(room)
        rooms.append(room)
    near = neighbours(shapes)
    for r in rooms:
        r.next_to = near.get(r.room_id, [])
    plan = BuildingPlan(source="picture", floors=[PlanFloor(floor_id="floor-1", name=name, rooms=rooms)])
    plan.notes = ["Drawn from a picture. Compare each room with it. Where one is wrong or missing, draw it as a box.", *check(plan)]
    return plan


__all__ = ["draw", "outlines", "tidy_picture"]
