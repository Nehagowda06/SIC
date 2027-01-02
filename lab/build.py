"""Write the virtual boards from config/. Run it after changing config/homes.yaml or an inventory.board-*.yaml:

  python lab/build.py

Each folder lab/<home>-<kind>/ then holds board.raspsim.json, which pyrasp.com can import (Lab, Projects, Import file),
and main.py, the same program as in that file, easier to read.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from copilot.contracts import DeviceConfig, Inventory
from copilot.policy import config_dir, load_building, load_inventory, load_policy

LAB = Path(__file__).parent
sys.path.insert(0, str(LAB))
from route import route  # noqa: E402

ROUTES = LAB / "routes.json"                                      # the way of every wire, as route.py found it
MODES = {"kit": "Virtual kit", "full": "Virtual full scale"}
BUZZER, BUTTON = 24, 25                                          # only on "full"
HEADER = {2: 3, 3: 5, 4: 7, 14: 8, 15: 10, 17: 11, 18: 12, 27: 13, 22: 15, 23: 16, 24: 18, 10: 19, 9: 21, 25: 22, 11: 23, 8: 24,
          7: 26, 5: 29, 6: 31, 12: 32, 13: 33, 19: 35, 16: 36, 26: 37, 20: 38, 21: 40}      # GPIO number -> pin on the header
POWER = {"GND": (39, "white"),              # white and not black: black cannot be seen on the dark page
          "3V3": (1, "red"), "5V": (2, "red")}
KNOB = {"co2": "CO2", "pm25": "PM25", "sound_level_db": "Noise in dBA"}
START = {"living": (24.5, 52), "studio": (24.6, 55), "bedroom": (23.5, 50), "kitchen": (24.8, 54), "children": (23.8, 51),
         "bathroom": (24.0, 57)}                                 # where the sliders start: everything in the usual range


def config(home_id: str, label: str, kind: str, inv: Inventory, meet) -> dict:
    full = kind == "full"
    return {
        "label": label, "mode": MODES[kind], "broker": meet.broker, "topic": f"{meet.topic}/{home_id}/{kind}",
        "devices": [{"bus": d.bus, "channels": [{"id": c.channel_id, "step": c.resolution} for c in d.channels]}
                    for d in inv.devices],
        "relays": {c.control_id: c.bus["pin"] for c in inv.controls} | {w.switch_id: w.bus["pin"] for w in inv.switches},
        "buzzer": BUZZER if full else None, "button": BUTTON if full else None, "screen": True}


def by_hand(**fields: float) -> dict:
    """The settings of a sensor whose sliders a person moves."""
    return {"fields": {k: {"source": "manual", "value": v} for k, v in fields.items()}}


class Drawing:
    """The parts, and which pins belong together. route.py then finds a way for every wire."""

    def __init__(self):
        self.parts, self.nets = [], []
        self.part("pi", "pi4b", 0, 0)

    def part(self, id_: str, type_: str, x: float, y: float, label: str | None = None, feed: dict | None = None, **props) -> None:
        self.parts.append({"id": id_, "typeId": type_, "typeVersion": 1, "label": label, "x": x, "y": y, "rotation": 0,
                           "props": props, "feed": feed or {}, "groupId": None})

    def net(self, colour: str, *pins: str | int) -> None:
        """Pins that are joined. A number is a GPIO of the Raspberry Pi."""
        pins = [f"pi:P{HEADER[p]}" if isinstance(p, int) else p for p in pins]
        self.nets.append((f"{colour}-{len(self.nets)}", colour, pins))

    def power(self, name: str, *pins: str) -> None:
        """Passed on from part to part, so few wires leave the Raspberry Pi."""
        pin, colour = POWER[name]
        self.net(colour, f"pi:P{pin}", *pins)


def dht(d: DeviceConfig, inv: Inventory, x: float, y: float, out: Drawing) -> str:
    t, h = START[d.zone_id]
    out.part(d.device_id, "dht22", x, y, f"{inv.zones[d.zone_id].label}: {d.model}", by_hand(tempC=t, humidityPct=h))
    out.net("yellow", d.bus["pin"], f"{d.device_id}:DATA")
    return d.device_id


def kit(inv: Inventory) -> Drawing:
    """Our own parts on our own breadboard, wired hole by hole as in deploy/README.md."""
    out, by = Drawing(), {d.bus["type"]: d for d in inv.devices}
    room = lambda d: f"{inv.zones[d.zone_id].label}: {d.model}"  # noqa: E731
    out.part("board", "breadboard-half", 46, 8, "Breadboard")
    d = dht(by["dht"], inv, 48, -12, out)
    out.part("pull", "resistor", 48, 13, "10k. The real DHT11 board has it built in", ohms=10000)      # on holes c2 and c5
    out.net("red", "board:top+3", "board:a2")
    out.net("yellow", f"{d}:DATA", "board:a5")
    gas, sound = by["gas"], by["sound"]
    out.part("mq", "mq2", 64, -12, room(gas), by_hand(gasPpm=50), thresholdV=1.5)
    for n, row in enumerate((12, 13, 14)):                                            # three 10k in a row: holes 20, 23, 26 and 29
        out.part(f"r{n + 1}", "resistor", 66 + 3 * n, row, "10k", ohms=10000)
    out.net("orange", "mq:DO", "board:a20")
    out.net("orange", gas.bus["pin"], "board:a23")
    out.net("white", "board:top-24", "board:a29")
    out.part("ear", "sound-sensor", 92, -9, room(sound), by_hand(soundDb=45))
    out.net("green", sound.bus["pin"], "ear:DO")
    out.part("screen", "lcd1602", 0, 30, "Stands in for our 7 inch screen")
    out.net("blue", 2, "screen:SDA")
    out.net("green", 3, "screen:SCL")
    out.net("red", "pi:P1", "board:top+1")
    out.net("white", "pi:P6", "board:top-1")
    out.net("red", "board:top+2", f"{d}:VCC")
    out.net("white", "board:top-5", f"{d}:GND")
    out.net("red", "pi:P2", "mq:VCC")
    out.net("red", "pi:P4", "screen:VCC")
    out.net("white", "board:top-20", "mq:GND")
    out.net("white", "pi:P9", "screen:GND")
    out.net("red", "board:top+25", "ear:+")
    out.net("white", "board:top-25", "ear:GND")
    return out


def full(inv: Inventory) -> Drawing:
    out = Drawing()
    groups = {k: [d for d in inv.devices if d.bus["type"] == k] for k in ("dht", "gas", "knob")}
    v5, v3, ground = [], [], []
    for n, (id_, zone_id, text, pin) in enumerate(
            [(c.control_id, c.zone_id, c.label, c.bus["pin"]) for c in inv.controls]
            + [(w.switch_id, w.zone_id, w.label, w.bus["pin"]) for w in inv.switches]):
        out.part(id_, "relay", 2 + 24 * (n % 4), -26 - 13 * (n // 4), f"{inv.zones[zone_id].label}: {text}", trigger="high")
        v5.append(f"{id_}:DC+")
        ground.append(f"{id_}:DC-")
        out.net("green", pin, f"{id_}:IN")
    for n, d in enumerate(groups["dht"]):
        i, x = d.device_id, 52 + 16 * n
        dht(d, inv, x, -2, out)
        out.part(f"{i}-r", "resistor", x, 12, "10k pull-up", ohms=10000)
        v3 += [f"{i}:VCC", f"{i}-r:1"]
        ground.append(f"{i}:GND")
        out.net("yellow", f"{i}:DATA", f"{i}-r:2")
    for n, d in enumerate(groups["gas"]):       # its output swings to 5 V, too much for the Pi: two resistors divide it
        i, x = d.device_id, 52 + 34 * n
        out.part(i, "mq2", x, 20, f"{inv.zones[d.zone_id].label}: {d.model}", by_hand(gasPpm=50), thresholdV=1.5)
        out.part(f"{i}-r1", "resistor", x + 18, 24, "10k", ohms=10000)
        out.part(f"{i}-r2", "resistor", x + 18, 28, "20k", ohms=20000)
        v5.append(f"{i}:VCC")
        ground += [f"{i}:GND", f"{i}-r2:2"]
        out.net("orange", f"{i}:DO", f"{i}-r1:1")
        out.net("orange", d.bus["pin"], f"{i}-r1:2", f"{i}-r2:1")
    if groups["knob"]:
        out.part("adc", "mcp3008", 54, 40, "MCP3008: lets the Pi read analog parts")
        v3 += ["adc:VDD", "adc:VREF"]
        ground += ["adc:AGND", "adc:DGND"]
        for pin, to in (("CLK", 11), ("DOUT", 9), ("DIN", 10), ("CS", 8)):
            out.net("blue", to, f"adc:{pin}")
        for n, d in enumerate(groups["knob"]):
            b, i = d.bus, d.device_id
            out.part(i, "potentiometer", 72 + 12 * n, 40, f"{inv.zones[d.zone_id].label}: {KNOB[d.channels[0].measurand]}, {b['from']} to {b['to']}",
                     by_hand(position=round((b["start"] - b["from"]) / (b["to"] - b["from"]) * 100, 1)), ohms=10000)
            ground.append(f"{i}:1")
            v3.append(f"{i}:3")
            out.net("blue", f"adc:CH{b['adc']}", f"{i}:W")
    out.part("screen", "lcd1602", 0, 32, "Small display")
    out.net("blue", 2, "screen:SDA")
    out.net("green", 3, "screen:SCL")
    out.part("buzzer", "buzzer-active", 6, -14, "Alarm", kind="piezo")
    out.net("orange", BUZZER, "buzzer:+")
    out.part("button", "push-button", 18, -14, "Quiet")
    out.net("yellow", BUTTON, "button:A2")
    v5.append("screen:VCC")
    ground += ["screen:GND", "buzzer:-", "button:B2"]
    out.power("5V", *v5)
    out.power("3V3", *v3)
    out.power("GND", *ground)
    return out


def board(name: str, label: str, kind: str, inv: Inventory, program: str) -> dict:
    out = {"kit": kit, "full": full}[kind](inv)
    ways = [[p for p in out.parts], [pins for _, _, pins in out.nets], (LAB / "route.py").read_text(encoding="utf-8")]
    mark = hashlib.sha256(json.dumps(ways, sort_keys=True).encode()).hexdigest()[:16]
    saved = json.loads(ROUTES.read_text(encoding="utf-8")) if ROUTES.exists() else {}
    if same := next((s for s in saved.values() if s["of"] == mark), None):
        saved[name] = same                                # finding the ways takes a while, so they are kept
    else:
        wires, crossings = route(out.parts, out.nets)
        print(f"{name}: {len(wires)} wires, {crossings} crossings")
        saved[name] = {"of": mark, "wires": wires}
    ROUTES.write_text(json.dumps(saved, separators=(",", ":")), encoding="utf-8", newline="\n")
    colour = lambda w: next(c for _, c, pins in out.nets if w["fromRef"] in pins and w["toRef"] in pins)  # noqa: E731
    return {
        "formatVersion": 1,
        "project": {"name": f"AVEXA {label} - {MODES[kind]}", "description": "A Raspberry Pi that sends its readings to the AVEXA copilot.",
                    "boardModel": "pi4b", "seed": 7, "environment": {}, "settings": {}},
        "components": out.parts, "wires": [w | {"color": f"wire-{colour(w)}"} for w in saved[name]["wires"]],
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
            out[folder / "board.raspsim.json"] = json.dumps(board(f"{home_id}-{kind}", home.label, kind, inv, main), indent=1, ensure_ascii=False) + "\n"
    return out


if __name__ == "__main__":
    for path, content in files().items():
        path.parent.mkdir(exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        print(path)
