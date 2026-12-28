"""Readings that a Raspberry Pi sent here (copilot.relay). The api stores the newest one, this driver reads it.

The Pi keeps its own copy, and its own alarm: an alert there never waits for this machine.
"""

from __future__ import annotations

from copilot.contracts import DeviceConfig, Inventory, RawReading
from copilot.store import Clock, Store

from ..base import BaseDriver

LATE_S = 4.0            # the network may take this long on top of the sensor's own pace


def remote_copy(inventory: Inventory, db: str) -> Inventory:
    """The same sensors, read through the network. The Pi reports a warm-up itself, as a failed reading."""
    data = inventory.model_dump()
    data["outputs"], data["controls"] = [{"kind": "console"}], []
    for d in data["devices"]:
        d.update(driver="remote", options={"db": db})
        for c in d["channels"]:
            c.update(burn_in_s=0, warmup_s=0)
    return Inventory.model_validate(data)


class Driver(BaseDriver):
    sender, late_s = "the Raspberry Pi", LATE_S

    def __init__(self, config: DeviceConfig, clock=None):
        super().__init__(config)
        self._clock = clock or Clock()

    def read(self) -> list[RawReading]:
        with Store(self.config.options["db"]) as store:
            sent = store.remote_readings()
        return [self._one(c.channel_id, sent.get(c.channel_id)) for c in self.config.channels]

    def _one(self, cid: str, row: dict | None) -> RawReading:
        if row is None:
            return RawReading(channel_id=cid, value=None, error=f"no reading from {self.sender} yet")
        waited = (self._clock.mono_ns() - row["received_ns"]) / 1e9
        if not 0 <= waited or waited + row["age_s"] > 2 * self.config.interval_s + self.late_s:
            return RawReading(channel_id=cid, value=None, error=f"no new reading from {self.sender}")
        return RawReading(channel_id=cid, value=row["value"], raw=row["raw"], error=row["error"])
