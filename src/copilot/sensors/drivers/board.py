"""Readings from a virtual board: a simulated Raspberry Pi in a web page (lab/). The api stores the newest one, this reads it.

A person moves the sliders there, so the values are made up. They are labelled as simulated, never as live.
"""

from __future__ import annotations

from copilot.contracts import Inventory, Origin

from . import remote


def board_copy(inventory: Inventory, db: str) -> Inventory:
    data = inventory.model_dump()
    for d in data["devices"]:
        d["options"] = d["options"] | {"db": db}
    return Inventory.model_validate(data)


class Driver(remote.Driver):
    origin = Origin.SIM
    sender, late_s = "the virtual board", 6.0        # it runs in a browser, often slower than real time
