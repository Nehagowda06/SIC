"""Write the virtual boards from config/. Run it after changing config/homes.yaml or an inventory.board-*.yaml:

  python lab/build.py

Each folder lab/<home>-<kind>/ then holds board.raspsim.json, which pyrasp.com can import (Lab, Projects, Import file),
and main.py, the same program as in that file, easier to read.
"""

from __future__ import annotations

import json
from pathlib import Path

from copilot.contracts import DeviceConfig, Inventory
from copilot.policy import config_dir, load_building, load_inventory, load_policy

LAB = Path(__file__).parent
MODES = {"kit": "Virtual kit", "full": "Virtual full scale"}
BUZZER, BUTTON = 24, 25                                          # only on "full", like the small display
HEADER = {2: 3, 3: 5, 4: 7, 14: 8, 15: 10, 17: 11, 18: 12, 27: 13, 22: 15, 23: 16, 24: 18, 10: 19, 9: 21, 25: 22, 11: 23, 8: 24,
          7: 26, 5: 29, 6: 31, 12: 32, 13: 33, 19: 35, 16: 36, 26: 37, 20: 38, 21: 40}      # GPIO number -> pin on the header
POWER = {"GND": (39, "black"), "3V3": (1, "red"), "5V": (2, "red")}
START = {"living": (24.5, 52), "studio": (24.6, 55), "bedroom": (23.5, 50), "kitchen": (24.8, 54), "children": (23.8, 51),
         "bathroom": (24.0, 57)}                                 # where the sliders start: everything in the usual range


def config(home_id: str, label: str, kind: str, inv: Inventory, meet) -> dict:
    full = kind == "full"
    return {
        "label": label, "mode": MODES[kind], "broker": meet.broker, "topic": f"{meet.topic}/{home_id}/{kind}",
        "devices": [{"bus": d.bus, "channels": [{"id": c.channel_id, "step": c.resolution} for c in d.channels]}
                    for d in inv.devices],
        "relays": {c.control_id: c.bus["pin"] for c in inv.controls} | {w.switch_id: w.bus["pin"] for w in inv.switches},
        "buzzer": BUZZER if full else None, "button": BUTTON if full else None, "screen": full}


def by_hand(**fields: float) -> dict:
    """The settings of a sensor whose sliders a person moves."""
    return {"fields": {k: {"source": "manual", "value": v} for k, v in fields.items()}}


class Drawing:
    def __init__(self):
        self.parts, self.wires, self.rail = [], [], {}
        self.part("pi", "pi4b", 0, 0)

    def part(self, id_: str, type_: str, x: float, y: float, label: str | None = None, feed: dict | None = None, **props) -> None:
        self.parts.append({"id": id_, "typeId": type_, "typeVersion": 1, "label": label, "x": x, "y": y, "rotation": 0,
                           "props": props, "feed": feed or {}, "groupId": None})

    def new_row(self) -> None:
        self.rail = {}

    def wire(self, to: str, source: str | int, colour: str = "green") -> None:
        """`source` is a GPIO number, GND, 3V3, 5V, or a pin of another part."""
        if source in POWER:              # passed on from part to part, so few wires cross the drawing
            pin, colour = POWER[source]
            last = self.rail.get(source, f"pi:P{pin}")
            self.rail[source] = to
            source = last
        elif isinstance(source, int):
            source = f"pi:P{HEADER[source]}"
        self.wires.append({"id": f"w{len(self.wires) + 1}", "fromRef": source, "toRef": to, "color": f"wire-{colour}", "path": []})


def sensor(d: DeviceConfig, inv: Inventory, x: float, y: float, out: Drawing) -> None:
    i, b, label = d.device_id, d.bus, f"{inv.zones[d.zone_id].label}: {d.model}"
    if b["type"] == "dht":
        t, h = START[d.zone_id]
        out.part(i, "dht22", x, y, label, by_hand(tempC=t, humidityPct=h))
        out.part(f"{i}-r", "resistor", x + 6, y + 4, "10k pull-up", ohms=10000)
        for pin, to in (("VCC", "3V3"), ("GND", "GND")):
            out.wire(f"{i}:{pin}", to)
        out.wire(f"{i}:DATA", b["pin"], "yellow")
        out.wire(f"{i}-r:1", "3V3")
        out.wire(f"{i}-r:2", f"{i}:DATA", "yellow")
    elif b["type"] == "gas":      # its output swings to 5 V, too much for the Pi: two resistors divide it, as on the real one
        out.part(i, "mq2", x, y, label, by_hand(gasPpm=50), thresholdV=1.5)
        out.part(f"{i}-r1", "resistor", x + 10, y, "10k", ohms=10000)
        out.part(f"{i}-r2", "resistor", x + 10, y + 4, "20k", ohms=20000)
        for pin, to in (("VCC", "5V"), ("GND", "GND")):
            out.wire(f"{i}:{pin}", to)
        out.wire(f"{i}-r1:1", f"{i}:DO", "orange")
        out.wire(f"{i}-r1:2", b["pin"], "orange")
        out.wire(f"{i}-r2:1", b["pin"], "orange")
        out.wire(f"{i}-r2:2", "GND")
    elif b["type"] == "knob":
        out.part(i, "potentiometer", x, y, f"{inv.zones[d.zone_id].label}: {d.channels[0].measurand.upper()}, {b['from']} to {b['to']}",
                 by_hand(position=round((b["start"] - b["from"]) / (b["to"] - b["from"]) * 100, 1)), ohms=10000)
        out.wire(f"{i}:1", "GND")
        out.wire(f"{i}:3", "3V3")
        out.wire(f"adc:CH{b['adc']}", f"{i}:W", "blue")


def board(home_id: str, label: str, kind: str, inv: Inventory, program: str) -> dict:
    out = Drawing()
    groups = {k: [d for d in inv.devices if d.bus["type"] == k] for k in ("dht", "gas", "knob")}
    for n, d in enumerate(groups["dht"]):
        sensor(d, inv, 40 + 14 * n, 0, out)
    out.new_row()
    for n, d in enumerate(groups["gas"]):
        sensor(d, inv, 40 + 22 * n, 16, out)
    out.new_row()
    if groups["knob"]:
        out.part("adc", "mcp3008", 40, 32, "MCP3008: lets the Pi read analog parts")
        for pin, to in (("VDD", "3V3"), ("VREF", "3V3"), ("AGND", "GND"), ("DGND", "GND")):
            out.wire(f"adc:{pin}", to)
        for pin, to in (("CLK", 11), ("DOUT", 9), ("DIN", 10), ("CS", 8)):
            out.wire(f"adc:{pin}", to, "white")
        for n, d in enumerate(groups["knob"]):
            sensor(d, inv, 56 + 10 * n, 32, out)
    for n, (id_, zone_id, text, pin) in enumerate(
            [(c.control_id, c.zone_id, c.label, c.bus["pin"]) for c in inv.controls]
            + [(w.switch_id, w.zone_id, w.label, w.bus["pin"]) for w in inv.switches]):
        if n % 4 == 0:
            out.new_row()
        out.part(id_, "relay", 18 * (n % 4), -14 - 12 * (n // 4), f"{inv.zones[zone_id].label}: {text}", trigger="high")
        out.wire(f"{id_}:DC+", "5V")
        out.wire(f"{id_}:DC-", "GND")
        out.wire(f"{id_}:IN", pin, "green")
    out.new_row()
    if kind == "full":
        out.part("screen", "lcd1602", 0, 28, "Small display")
        for pin, to in (("VCC", "5V"), ("GND", "GND")):
            out.wire(f"screen:{pin}", to)
        out.wire("screen:SDA", 2, "blue")
        out.wire("screen:SCL", 3, "blue")
        out.part("buzzer", "buzzer-active", 86, 18, "Alarm", kind="piezo")
        out.wire("buzzer:+", BUZZER, "orange")
        out.wire("buzzer:-", "GND")
        out.part("button", "push-button", 96, 18, "Quiet")
        out.wire("button:A1", BUTTON, "white")
        out.wire("button:B1", "GND")
    return {
        "formatVersion": 1,
        "project": {"name": f"AVEXA {label} - {MODES[kind]}", "description": "A Raspberry Pi that sends its readings to the AVEXA copilot.",
                    "boardModel": "pi4b", "seed": 7, "environment": {}, "settings": {}},
        "components": out.parts, "wires": out.wires,
        "files": [{"path": "main.py", "content": program, "language": "python"}], "groups": [], "recordings": []}


def files() -> dict[Path, str]:
    building, policy = load_building(), load_policy()
    program = (LAB / "program.py").read_text(encoding="utf-8")
    out = {}
    for home_id, home in building.homes.items():
        for kind, b in home.boards.items():
            inv = load_inventory(config_dir() / b.inventory, policy.lexicon)
            settings = json.dumps(config(home_id, home.label, kind, inv, building.meet), ensure_ascii=False)
            main = f"# Made by lab/build.py from config/. Change it there, not here.\nimport json\nCONFIG = json.loads('''{settings}''')\n\n{program}"
            folder = LAB / f"{home_id}-{kind}"
            out[folder / "main.py"] = main
            out[folder / "board.raspsim.json"] = json.dumps(board(home_id, home.label, kind, inv, main), indent=1, ensure_ascii=False) + "\n"
    return out


if __name__ == "__main__":
    for path, content in files().items():
        path.parent.mkdir(exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        print(path)
