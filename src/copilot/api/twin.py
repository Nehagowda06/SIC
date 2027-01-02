"""The building as a graph: homes, rooms, sensors, what each one measures, and the equipment that serves a room.

It is read from the same inventory the edge process runs on, so it cannot say something else than the system does.
`brick()` writes it in Brick 1.4 (https://brickschema.org), which building software from other makers can read.
"""

from __future__ import annotations

import json
import re

from copilot.contracts import ChannelConfig, Inventory

from .building import Building
from .service import EdgeNotReady

# Every class here exists in Brick 1.4.4 (tests/test_work.py has the list we checked). Brick has no class for a dehumidifier
# or a fan that brings fresh air in, so those get the nearest broader one. A gas sensor that cannot name a gas is a Gas_Sensor.
POINT = {"air_temperature": "Air_Temperature_Sensor", "relative_humidity": "Relative_Humidity_Sensor", "co2": "CO2_Level_Sensor",
         "pm25": "PM2.5_Level_Sensor", "gas_response_ratio": "Gas_Sensor", "gas_threshold_output": "Gas_Sensor",
         "electricity_used": "Electrical_Energy_Usage_Sensor"}
AIR = {"supply": "Supply_Air_Temperature_Sensor", "supply_set": "Supply_Air_Temperature_Setpoint", "outdoor": "Outside_Air_Temperature_Sensor",
       "mixed": "Mixed_Air_Temperature_Sensor", "return": "Return_Air_Temperature_Sensor", "fan": "Fan_On_Off_Status", "cooling": "Valve_Command",
       "heating": "Valve_Command", "damper": "Damper_Position_Command", "occupied": "Occupancy_Status"}
UNIT = {"air conditioner": "Wall_Air_Conditioner", "fan": "Fan", "exhaust_fan": "Exhaust_Fan", "fresh_air_fan": "Fan", "humidifier": "Humidifier"}


def beside(inv: Inventory, channel_id: str) -> list[ChannelConfig]:
    """The other values that the same physical sensor gives."""
    return [c for c in inv.device_of(channel_id).channels if c.channel_id != channel_id]


def elsewhere(inv: Inventory, channel_id: str) -> list[tuple[str, ChannelConfig]]:
    """The same quantity in the other rooms, as (room, channel)."""
    own = inv.device_of(channel_id)
    kind = next(c.measurand for c in own.channels if c.channel_id == channel_id)
    return [(d.zone_id, c) for d in inv.devices for c in d.channels if c.measurand == kind and d.zone_id != own.zone_id]


def _local(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def brick(building: Building) -> str:
    """Turtle text. Only homes whose edge process has run at least once have rooms and sensors in it.

    Plans in use add their floors, rooms and equipment. A room of theirs that is linked to one of ours is the same thing, once."""
    out = ["@prefix brick: <https://brickschema.org/schema/Brick#> .", "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
           "@prefix unit: <http://qudt.org/vocab/unit/> .", "@prefix : <urn:avexa:building#> .", ""]

    def thing(id_: str, kind: str, label: str, area: float | None = None, **relations: str) -> None:
        lines = [f":{id_} a brick:{kind}", f"    rdfs:label {json.dumps(label, ensure_ascii=False)}"]
        out.append(" ;\n".join(lines + [f"    brick:{r} :{to}" for r, to in relations.items()]
                              + ([f"    brick:area [ brick:value {area} ; brick:hasUnit unit:M2 ]"] if area else [])) + " .")

    thing("building", "Building", building.name)
    plans = building.plans.used() if building.plans else []
    drawn = {ours: (f"plan{n}.{_local(floor.floor_id)}", room) for n, _, plan, links in plans for floor in plan.floors
             for room in floor.rooms if (ours := links.get(room.room_id))}
    written = {}                     # (plan, room in it) -> our name for it
    for h in building.homes.values():
        home = _local(h.home_id)
        thing(home, "Zone", h.label, isPartOf="building")
        try:
            with h.service.open() as s:
                inv = h.service.edge(s).inventory
        except EdgeNotReady:
            continue
        for zone_id, z in inv.zones.items():
            floor, room = drawn.get((h.home_id, zone_id), (None, None))
            thing(f"{home}.{_local(zone_id)}", "Room", z.label, room.area_m2 if room else None, isPartOf=home, **({"hasLocation": floor} if floor else {}))
            if room:
                written[floor, room.room_id] = f"{home}.{_local(zone_id)}"
        meters = {m.channel_id: "Building_Electrical_Meter" if m.shared else "Electrical_Meter" for m in inv.meters}
        air = {channel: (u.unit_id, AIR[point]) for u in inv.air_units for point, channel in u.points.items()}
        for d in inv.devices:
            room = f"{home}.{_local(d.zone_id)}"
            thing(f"{home}.{_local(d.device_id)}", next((meters[c.channel_id] for c in d.channels if c.channel_id in meters), "Sensor_Equipment"), d.model, hasLocation=room)
            for c in d.channels:
                unit, kind = air.get(c.channel_id, (d.device_id, POINT.get(c.measurand, "Sensor")))
                thing(f"{home}.{_local(c.channel_id)}", kind, c.channel_id, isPointOf=f"{home}.{_local(unit)}", hasLocation=room)
        for c in inv.controls:
            thing(f"{home}.{_local(c.control_id)}", UNIT.get(c.label, "HVAC_Equipment"), c.label, feeds=f"{home}.{_local(c.zone_id)}")
        for u in inv.air_units:
            thing(f"{home}.{_local(u.unit_id)}", "Air_Handling_Unit", u.label, hasLocation=f"{home}.{_local(u.zone_id)}")
        for w in inv.switches:
            thing(f"{home}.{_local(w.switch_id)}", UNIT.get(w.kind, "HVAC_Equipment"), w.label, feeds=f"{home}.{_local(w.zone_id)}")
    for n, name, plan, _ in plans:
        for floor in plan.floors:
            level = f"plan{n}.{_local(floor.floor_id)}"
            thing(level, "Floor", f"{name}, {floor.name}", isPartOf="building")
            for room in floor.rooms:
                if (level, room.room_id) not in written:
                    written[level, room.room_id] = f"plan{n}.{_local(room.room_id)}"
                    thing(f"plan{n}.{_local(room.room_id)}", "Room", room.name or "Room", room.area_m2, isPartOf=level)
            for t in floor.things:
                thing(f"plan{n}.{_local(t.thing_id)}", t.brick, t.name, hasLocation=written.get((level, t.room_id), level))
    # A name with a dot is legal in Turtle as long as the dot is not the last character.
    return "\n".join(out) + "\n"


__all__ = ["beside", "brick", "elsewhere"]
