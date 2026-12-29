"""Draws the wires of a virtual board so that each one can be followed with the eye.

A wire goes around the parts, keeps its distance from other wires, crosses them only where it must and always at a right
angle, and turns with a cut corner. Two wires never lie on top of each other.
"""

from __future__ import annotations

import heapq
import random

# Size in cells, and where each pin sits: as pyrasp.com draws the parts.
SHAPES: dict[str, tuple[int, int, dict[str, tuple[int, int]]]] = {
    "pi4b": (34, 22, {f"P{n}": (3 + (n - 1) // 2, n % 2) for n in range(1, 41)}),
    "dht22": (6, 10, {"VCC": (1, 9), "DATA": (2, 9), "NC": (3, 9), "GND": (4, 9)}),
    "mq2": (13, 8, {"VCC": (12, 2), "GND": (12, 3), "DO": (12, 4), "AO": (12, 5)}),
    "resistor": (4, 1, {"1": (0, 0), "2": (3, 0)}),
    "mcp3008": (8, 4, {**{f"CH{n}": (n, 3) for n in range(8)}, "VDD": (0, 0), "VREF": (1, 0), "AGND": (2, 0), "CLK": (3, 0),
                       "DOUT": (4, 0), "DIN": (5, 0), "CS": (6, 0), "DGND": (7, 0)}),
    "potentiometer": (3, 4, {"1": (0, 3), "W": (1, 3), "3": (2, 3)}),
    "relay": (13, 7, {"DC+": (0, 0), "DC-": (0, 1), "IN": (0, 2), "NO": (12, 1), "COM": (12, 3), "NC": (12, 5)}),
    "lcd1602": (33, 14, {"GND": (0, 5), "VCC": (0, 6), "SDA": (0, 7), "SCL": (0, 8)}),
    "sound-sensor": (9, 4, {"AO": (0, 0), "GND": (0, 1), "+": (0, 2), "DO": (0, 3)}),
    "breadboard-half": (32, 19, {
        **{f"{row}{n}": (n, 3 + i + (2 if i > 4 else 0)) for i, row in enumerate("abcdefghij") for n in range(1, 31)},
        **{f"{rail}{n}": (1 + n + (n - 1) // 5, y) for rail, y in (("top-", 1), ("top+", 2), ("bottom+", 16), ("bottom-", 17)) for n in range(1, 26)}}),
    "buzzer-active": (4, 4, {"+": (1, 3), "-": (2, 3)}),
    "push-button": (3, 3, {"A1": (0, 0), "A2": (0, 2), "B1": (2, 0), "B2": (2, 2)}),
}
STEP = 2                     # nodes for each cell, so a wire can pass between two pins of the header
MARGIN = 12                  # free cells around the drawing
BEND, CROSS, CLOSE, NEXT_TO = 7.0, 14.0, 5.0, 0.4
MOVES = ((1, 0), (0, 1), (-1, 0), (0, -1))

Node = tuple[int, int]


class Router:
    def __init__(self, parts: list[dict], used: set[str]):
        self.pins: dict[str, Node] = {}
        self.body: set[Node] = set()
        self.over: set[Node] = set()
        self.straight: set[Node] = set()             # between the pins of the header: only straight up
        self.right_of: set[Node] = set()             # each odd pin leaves by the gap on its left, so every one has its own
        xs, ys = [], []
        for p in parts:
            w, h, pins = SHAPES[p["typeId"]]
            x, y = p["x"], p["y"]
            xs += [x, x + w]
            ys += [y, y + h]
            cells = {(i, j) for i in range(x * STEP - 1, (x + w - 1) * STEP + 2) for j in range(y * STEP - 1, (y + h - 1) * STEP + 2)}
            if p["typeId"].startswith("breadboard"):
                self.over |= cells                      # wires do lie on a breadboard, but should not wander over it
            else:
                self.body |= cells
            for name, (px, py) in pins.items():
                if p["typeId"].startswith("breadboard") and f"{p['id']}:{name}" not in used:
                    continue                        # a wire may pass over an empty hole
                self.pins[f"{p['id']}:{name}"] = ((x + px) * STEP, (y + py) * STEP)
            if p["typeId"] == "pi4b":               # the odd pins are behind the even ones: leave the gaps between them open
                self.body -= {((x + n) * STEP + 1, y * STEP + j) for n in range(2, 23) for j in range(-1, 3)}
                self.straight |= {(i, y * STEP + j) for i in range(x * STEP, (x + 25) * STEP) for j in (-1, 0, 1)}
                self.right_of |= {((x + 3 + n) * STEP + 1, (y + 1) * STEP) for n in range(20)}
                self.body -= {(i, y * STEP - 1) for i in range(x * STEP, (x + 25) * STEP)}
        self.taken_pins = set(self.pins.values())
        self.low = (min(xs) - MARGIN) * STEP, (min(ys) - MARGIN) * STEP
        self.high = (max(xs) + MARGIN) * STEP, (max(ys) + MARGIN) * STEP
        self.front: dict[Node, str] = {}             # the space in front of a pin, kept free for its own wire
        for name in used:
            pin = self.pins[name]
            for dx, dy in MOVES:
                out = [n for n in ((pin[0] + k * dx, pin[1] + k * dy) for k in range(1, 9))]
                free = next((k for k, n in enumerate(out) if n not in self.body and n not in self.taken_pins), None)
                if free is not None and free <= 3 and not any(n in self.taken_pins for n in out[:free]):
                    self.front |= {n: name for n in out[free:free + 4]}
        self.edges: dict[tuple[Node, Node], str] = {}             # a stretch of wire -> its net
        self.nodes: dict[Node, set[str]] = {}

    def way_out(self, pin: Node) -> set[Node]:
        """The cells of its own part that a wire may cross to reach this pin: the shortest straight way out."""
        best: list[Node] | None = None
        for dx, dy in MOVES:
            way, n = [], (pin[0] + dx, pin[1] + dy)
            while n in self.body and len(way) < 8 and n not in self.taken_pins:
                way.append(n)
                n = n[0] + dx, n[1] + dy
            if n not in self.body and n not in self.taken_pins and (best is None or len(way) < len(best)):
                best = way
        return {pin, *(best or [])}

    def find(self, sources: list[str], target: str, net: str) -> tuple[str, list[Node]]:
        """The best way from any of the pins in `sources` to `target`."""
        goal, open_ = self.pins[target], self.way_out(self.pins[target])
        starts = {self.pins[s]: s for s in sources}
        for s in starts:
            open_ |= self.way_out(s)
        guess = lambda n: (abs(n[0] - goal[0]) + abs(n[1] - goal[1])) * 0.5  # noqa: E731
        queue = [(guess(s), 0.0, s, -1) for s in starts]
        cost, came = {(s, -1): 0.0 for s in starts}, {}
        while queue:
            _, c, n, d = heapq.heappop(queue)
            if c > cost.get((n, d), 1e9):
                continue
            if n == goal:
                way = [n]
                while (n, d) in came:
                    n, d = came[(n, d)]
                    way.append(n)
                return starts[way[-1]], way[::-1]
            for nd, (dx, dy) in enumerate(MOVES):
                if d >= 0 and (nd + 2) % 4 == d:
                    continue
                m = n[0] + dx, n[1] + dy
                if not (self.low[0] <= m[0] <= self.high[0] and self.low[1] <= m[1] <= self.high[1]):
                    continue
                if nd in (0, 2) and (m in self.straight or n in self.straight) or m in self.right_of and nd == 0 or n in self.right_of and nd == 2 or m in self.body and m not in open_ or m in self.taken_pins and m != goal:
                    continue
                nc = c + (1.5 if m in self.over else 0.5) + (BEND if d not in (-1, nd) else 0)
                if (min(n, m), max(n, m)) in self.edges:                # on top of another wire: only when nothing else is left
                    nc += 400
                if self.front.get(m, target) not in (target, *sources):
                    nc += 6
                if m in self.nodes and m != goal:
                    if (m, nd) in self.turns or d not in (-1, nd):      # only straight across, and never where another wire turns
                        nc += 60
                    nc += CROSS
                for side in ((dy, dx), (-dy, -dx)):                     # wires that run beside this one
                    if (m[0] + side[0], m[1] + side[1]) in self.nodes:
                        nc += CLOSE
                    elif (m[0] + 2 * side[0], m[1] + 2 * side[1]) in self.nodes:
                        nc += NEXT_TO
                if nc < cost.get((m, nd), 1e9):
                    cost[(m, nd)] = nc
                    came[(m, nd)] = (n, d)
                    heapq.heappush(queue, (nc + guess(m), nc, m, nd))
        raise RuntimeError(f"no way for a wire to {target}")

    turns: set = set()

    def draw(self, net: str, way: list[Node]) -> None:
        for a, b in zip(way, way[1:]):
            if a not in self.body and b not in self.body:         # several wires may share the last bit to a pin
                self.edges[(min(a, b), max(a, b))] = net
        for n in way[1:-1]:
            self.nodes.setdefault(n, set()).add(net)
        for a, b, c in zip(way, way[1:], way[2:]):
            if (a[0] - b[0], a[1] - b[1]) != (b[0] - c[0], b[1] - c[1]):
                self.turns |= {(b, d) for d in range(4)}


def corners(way: list[Node]) -> list[list[float]]:
    """Only the points where the wire turns, each turn cut to a slant."""
    turns = [way[0]] + [b for a, b, c in zip(way, way[1:], way[2:]) if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1])] + [way[-1]]
    out: list[list[float]] = []
    for a, b, c in zip(turns, turns[1:], turns[2:]):
        for other in (a, c):
            far = abs(other[0] - b[0]) + abs(other[1] - b[1])
            cut = min(1.0, far / 2 - 0.25 if far > 1 else 0.25)
            out.append([round((b[0] + cut * ((other[0] > b[0]) - (other[0] < b[0]))) / STEP, 3),
                        round((b[1] + cut * ((other[1] > b[1]) - (other[1] < b[1]))) / STEP, 3)])
    return out


def route(parts: list[dict], nets: list[tuple[str, str, list[str]]], tries: int = 3) -> tuple[list[dict], int]:
    """`nets`: (name, colour, pins), the first pin being where it comes from. Returns the wires and how often two cross."""
    best = None
    for seed in range(tries):
        r = Router(parts, {p for _, _, pins in nets for p in pins})
        r.turns = set()
        rng, wires, crossings = random.Random(seed), [], 0
        size = lambda n: sum(abs(r.pins[n[2][0]][0] - r.pins[p][0]) + abs(r.pins[n[2][0]][1] - r.pins[p][1]) for p in n[2][1:]) / len(n[2])  # noqa: E731
        for name, colour, pins in sorted(nets, key=lambda n: (len(n[2]) > 4, size(n) * rng.uniform(0.7, 1.3) if seed else size(n))):
            joined, waiting = [pins[0]], list(pins[1:])
            while waiting:                            # always the pin that is nearest to what is already connected
                near = lambda p: min(abs(r.pins[p][0] - r.pins[q][0]) + abs(r.pins[p][1] - r.pins[q][1]) for q in joined)  # noqa: E731
                target = min(waiting, key=near)
                waiting.remove(target)
                source, way = r.find(sorted(joined, key=lambda q: q), target, name)
                crossings += sum(n in r.nodes for n in way[1:-1])
                r.draw(name, way)
                joined.append(target)
                wires.append({"id": f"w{len(wires) + 1}", "fromRef": source, "toRef": target, "color": f"wire-{colour}", "path": corners(way)})
        if best is None or crossings < best[1]:
            best = wires, crossings
    return best
