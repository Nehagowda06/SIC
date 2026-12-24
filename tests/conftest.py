from __future__ import annotations

from pathlib import Path

import pytest

from copilot.contracts import (
    ChannelConfig, EvidenceItem, EvidencePack, Flag, FlagDetail, Inventory, Origin,
)
from copilot.policy import load_inventory, load_policy
from copilot.store import ApiStore, EdgeStore

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"


class FakeClock:
    boot_id = "boot-1"

    def __init__(self, start_s: float = 1000.0):
        self.now_s = start_s
        self.sync = True

    def mono_ns(self) -> int:
        return int(self.now_s * 1e9)

    def utc(self) -> str:
        return "2026-12-24T10:00:00.000+00:00"

    def synced(self) -> bool:
        return self.sync


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture(scope="session")
def policy():
    return load_policy(CONFIG)


@pytest.fixture
def inv(policy) -> Inventory:
    return load_inventory(CONFIG / "inventory.sim.yaml", policy.lexicon)


@pytest.fixture
def db(tmp_path):
    return str(tmp_path / "test.db")


def channel(**kw) -> ChannelConfig:
    base = dict(channel_id="c", measurand="air_temperature", unit="degC", range=(0, 50), accuracy=None,
                resolution=0.1, may_claim=["air_temperature"], calibration="factory", stale_after_s=5)
    return ChannelConfig(**{**base, **kw})


def gas_channel(**kw) -> ChannelConfig:
    base = dict(measurand="gas_response_ratio", unit="ratio", range=(0.1, 5), resolution=0.01,
                may_claim=["gas_response_ratio"], hazard=True, calibration="none",
                alarm=dict(direction="below", trigger=0.6, clear=0.8))
    return channel(**{**base, **kw})


class History:
    """Writes readings straight into a database, as the edge process would."""

    def __init__(self, db: str, inv: Inventory, clock: FakeClock):
        self.inv, self.clock = inv, clock
        self.store = EdgeStore(db)
        self.store.init_schema()
        self.hash = self.store.save_inventory(inv)
        self.beat()

    def beat(self):
        self.store.heartbeat("s1", self.clock.boot_id, self.clock.mono_ns(), self.clock.utc(), True, self.hash)

    def add(self, channel_id: str, value, ago_s: float = 0, flags=(), origin=Origin.SIM, boot_id=None) -> int:
        cfg, dev = self.inv.channel(channel_id), self.inv.device_of(channel_id)
        return self.store.add_observation(
            channel_id=channel_id, zone_id=dev.zone_id, value=value, raw=value, unit=cfg.unit,
            error=None if value is not None else "no answer", ts_utc=self.clock.utc(),
            mono_ns=int((self.clock.now_s - ago_s) * 1e9), boot_id=boot_id or self.clock.boot_id,
            clock_synced=True, origin=origin, session_id="s1", inventory_hash=self.hash,
            flags=[FlagDetail(flag=Flag(f)) for f in flags], validator_version="test")

    def ramp(self, channel_id: str, start: float, end: float, span_s: int = 1200, step_s: int = 10, **kw):
        n = span_s // step_s
        for i in range(n + 1):
            self.add(channel_id, round(start + (end - start) * i / n, 2), ago_s=span_s - i * step_s, **kw)

    def rooms(self, temp=25.0, rh=50.0, gas=1.0):
        """A quiet, healthy installation."""
        for cid, v in {"living.temp": temp, "living.rh": rh, "living.gas": gas,
                       "bedroom.temp": 23.0, "bedroom.rh": 45.0}.items():
            self.add(cid, v, flags=["UNCALIBRATED"] if cid == "living.gas" else ())


@pytest.fixture
def history(db, inv, clock):
    h = History(db, inv, clock)
    yield h
    h.store.close()


@pytest.fixture
def api_store(db, history):
    with ApiStore(db) as s:
        yield s


def item(handle: str, **kw) -> EvidenceItem:
    base = dict(kind="measured", label="Temperature, Living room", quantity="air_temperature", metric="latest",
                channel_ids=["living.temp"], zone_id="living", zone_label="Living room", value=26.4, unit="degC",
                decimals=1, origin="sim")
    return EvidenceItem(handle=handle, **{**base, **kw})


@pytest.fixture
def pack() -> EvidencePack:
    rh = dict(quantity="relative_humidity", channel_ids=["living.rh"], unit="pct", label="Humidity, Living room")
    return EvidencePack(
        question="test", created_utc="2026-12-24T10:00:00+00:00", origin="sim",
        items=[
            item("E1"),
            item("E2", **rh, value=61.0),
            item("E3", **rh, kind="derived", metric="trend", value=6.0, direction="rising", window_s=1800),
            item("E4", kind="unavailable", quantity="co2", metric=None, channel_ids=[], zone_id=None, zone_label=None,
                 value=None, unit=None, label="CO₂", reason="No CO₂ sensor is installed."),
            item("E5", kind="occupant_report", quantity=None, metric=None, channel_ids=[], zone_id=None,
                 zone_label=None, value=None, unit=None, label="What you told us", text="The room feels stuffy"),
            item("E6", kind="profile", quantity=None, metric=None, channel_ids=[], zone_id=None, zone_label=None,
                 value=None, unit=None, label="Your preferences", text="22 to 26 °C, 40 to 60 % humidity."),
            item("E7", quantity="gas_response_ratio", channel_ids=["living.gas"], unit="ratio", decimals=2,
                 value=0.98, label="Gas sensor response, Living room", quality="degraded", flags=["UNCALIBRATED"],
                 caveats=["This sensor is not calibrated, so only compare it with itself."]),
            item("E8", kind="visual", quantity=None, metric=None, channel_ids=[], zone_id=None, zone_label=None,
                 value=None, unit=None, label="Photo"),
            item("E9", kind="derived", quantity="heat_index", metric="heat_index",
                 channel_ids=["living.temp", "living.rh"], value=27.1, label="Heat index, Living room"),
        ],
        must_abstain_on=[], allowed_actions=["use_fan", "ac_dry", "open_window"],
        action_reasons={"use_fan": "Living room is warmer than your preferred range"},
        active_conditions=["too_warm"])
