"""Runs a trace through the real edge code on a made-up clock, then asks questions of the result."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from copilot.contracts import EvidencePack, Inventory, RawReading
from copilot.edge.collector import Delivery, Edge
from copilot.edge.outputs import Outputs
from copilot.evidence import PackBuilder
from copilot.policy import Policy
from copilot.store import ApiStore

from .traces import Trace

START_S = 100_000.0


class StepClock:
    boot_id = "eval"

    def __init__(self):
        self.now_s = START_S

    def mono_ns(self) -> int:
        return int(self.now_s * 1e9)

    def utc(self) -> str:
        return "2000-01-01T00:00:00.000+00:00"      # never shown: the clock is made up

    def synced(self) -> bool:
        return True


class World:
    def __init__(self, trace: Trace, inv: Inventory, policy: Policy, folder: str | Path):
        inv = inv.model_copy(update={"controls": []})      # a trace is watched, never acted on
        if trace.origin == "live":      # a recording is a replay, and every row says so
            inv = inv.model_copy(update={"devices": [
                d.model_copy(update={"driver": "replay", "options": {"path": trace.session}}) for d in inv.devices]})
        self.trace, self.inv, self.policy, self.clock = trace, inv, policy, StepClock()
        self.db = str(Path(folder) / f"{trace.session}-{trace.fault or 'clean'}.db")
        edge = Edge(inv, policy, self.db, clock=self.clock, outputs=Outputs([]))
        edge.store.db.execute("PRAGMA synchronous=OFF")      # a scratch database, thrown away afterwards
        due: dict[float, dict[str, list[RawReading]]] = defaultdict(lambda: defaultdict(list))
        for cid, rows in trace.rows.items():
            for t, v in rows:
                due[t][inv.device_of(cid).device_id].append(
                    RawReading(channel_id=cid, value=v, raw=v, error=None if v is not None else "no answer"))
        for t in sorted(due):
            self.clock.now_s = START_S + t
            for device_id, readings in due[t].items():
                edge.handle(Delivery(device_id, self.clock.mono_ns(), readings))
            edge.tick()
        edge.store.close()
        self.clock.now_s = START_S + trace.end_s + 0.5
        self.store = ApiStore(self.db)

    def pack(self, question: str) -> EvidencePack:
        return PackBuilder(self.store, self.inv, self.policy, self.policy.default_profile, boot_id="eval",
                           now_ns=self.clock.mono_ns(), now_utc=self.clock.utc(), clock_ok=True).build(question)

    def rows(self, channel_id: str):
        return self.store.window(channel_id, "eval", 0, self.store.recent(channel_id, "eval", 1)[0].origin)

    def close(self) -> None:
        self.store.close()
