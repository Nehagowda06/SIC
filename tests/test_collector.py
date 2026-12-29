"""The edge process as a whole, driven by hand with a fake clock."""

import sqlite3
import textwrap

import pytest
from conftest import CONFIG

import copilot.sensors.drivers as drivers_pkg
from copilot.contracts import Inventory, Origin, RawReading
from copilot.edge.collector import Delivery, Edge
from copilot.edge.lock import AlreadyRunning, acquire
from copilot.edge.outputs import Output, Outputs
from copilot.policy import load_inventory
from copilot.sensors import registry
from copilot.store import ApiStore, Store


class Spy(Output):
    def __init__(self):
        self.calls = []

    def alarm(self, text):
        self.calls.append(("alarm", text))

    def quiet(self):
        self.calls.append(("quiet", None))


@pytest.fixture
def spy():
    return Spy()


@pytest.fixture
def edge(inv, policy, db, clock, spy):
    e = Edge(inv, policy, db, clock=clock, outputs=Outputs([spy]))
    clock.now_s += 20      # past the simulated warm-up
    yield e
    e.store.close()


def deliver(edge, clock, device, step=1.0, **values):
    clock.now_s += step
    readings = [RawReading(channel_id=k.replace("_", "."), value=v, error=None if v is not None else "x")
                for k, v in values.items()]
    edge.handle(Delivery(device, clock.mono_ns(), readings))


def gas(edge, clock, *values):
    for v in values:
        deliver(edge, clock, "sim-gas-living", living_gas=v)


def climate(edge, clock, t, h, step=1.0):
    deliver(edge, clock, "sim-climate-living", step=step, living_temp=t, living_rh=h)


def test_gas_alert_reaches_the_output_and_the_database(edge, clock, spy):
    gas(edge, clock, 1.0, 1.0, 0.4, 0.4, 0.4)
    assert [c[0] for c in spy.calls] == ["alarm"]
    alert = next(a for a in edge.store.alerts() if a.kind == "GAS_RESPONSE_ELEVATED")
    assert alert.state == "active" and len(alert.observation_ids) == 3
    assert edge.store.db.execute("SELECT value FROM observations WHERE id = ?", (alert.observation_ids[0],)).fetchone()[0] == 0.4


def test_readings_flagged_as_spikes_still_raise_the_alert(edge, clock, spy):
    """Rule 3. This is the case a filter in front of the safety path would lose."""
    gas(edge, clock, *[1.0, 1.01] * 8)
    gas(edge, clock, 0.3, 0.3, 0.3)
    rows = edge.store.recent("living.gas", clock.boot_id, 3)
    assert all("SPIKE" in o.flags for o in rows)
    assert spy.calls and spy.calls[0][0] == "alarm"


def test_alert_fires_even_when_the_database_is_broken(edge, clock, spy, monkeypatch):
    def broken(*a, **k):
        raise sqlite3.OperationalError("disk full")
    monkeypatch.setattr(edge.store, "add_observation", broken)
    monkeypatch.setattr(edge.store, "open_alert", broken)
    gas(edge, clock, 0.4, 0.4, 0.4)
    assert spy.calls[0][0] == "alarm"
    monkeypatch.undo()
    edge.tick()            # the database is back, so the alert is written now
    assert any(a.kind == "GAS_RESPONSE_ELEVATED" for a in edge.store.alerts())


def test_alert_fires_even_when_quality_checks_crash(edge, clock, spy, monkeypatch):
    monkeypatch.setattr(edge._channels["living.gas"].validator, "check", lambda *a: 1 / 0)
    gas(edge, clock, 0.4, 0.4, 0.4)
    assert spy.calls[0][0] == "alarm"


def test_alert_fires_even_when_our_own_network_and_the_events_crash(edge, clock, spy, monkeypatch):
    monkeypatch.setattr("copilot.edge.collector.judge", lambda *a, **kw: 1 / 0)
    monkeypatch.setattr(edge._tracker, "update", lambda *a, **kw: 1 / 0)
    climate(edge, clock, 25.0, 50.0)
    edge.tick()
    gas(edge, clock, 0.4, 0.4, 0.4)
    assert spy.calls and spy.calls[0][0] == "alarm"


def test_one_broken_output_does_not_silence_the_others(spy):
    class Broken(Output):
        def alarm(self, text):
            raise RuntimeError
    Outputs([Broken(), spy]).alarm("x")
    assert spy.calls == [("alarm", "x")]


def test_buzzer_stops_without_the_api_but_the_alert_waits_for_a_person(edge, clock, spy, db):
    gas(edge, clock, 0.4, 0.4, 0.4, *[1.0] * 65)
    assert spy.calls[-1][0] == "quiet"
    alert = next(a for a in edge.store.open_alerts() if a.kind == "GAS_RESPONSE_ELEVATED")
    assert alert.state == "cleared" and alert.needs_attention
    with ApiStore(db) as s:
        s.acknowledge(alert.id, "resident")
    assert not [a for a in edge.store.open_alerts() if a.kind == "GAS_RESPONSE_ELEVATED"]


def test_a_failed_read_is_stored_with_its_reason(edge, clock):
    climate(edge, clock, None, 50.0)
    row = edge.store.recent("living.temp", clock.boot_id, 1)[0]
    assert row.value is None and row.error == "x" and "READ_FAILED" in row.flags


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_nan_and_infinity_are_failed_reads(edge, clock, bad):
    climate(edge, clock, bad, 50.0)
    assert edge.store.recent("living.temp", clock.boot_id, 1)[0].value is None


def test_a_missing_channel_in_a_delivery_leaves_a_row(edge, clock):
    deliver(edge, clock, "sim-climate-living", living_temp=25.0)
    assert "nothing for this channel" in edge.store.recent("living.rh", clock.boot_id, 1)[0].error


def test_a_hung_device_leaves_rows_and_a_monitoring_alert(edge, clock):
    gas(edge, clock, 1.0)
    for _ in range(100):
        clock.now_s += 0.1
        edge.tick()
    rows = edge.store.recent("living.gas", clock.boot_id)
    assert rows[0].error.startswith("no answer within")
    assert 6 <= sum(o.value is None for o in rows) <= 9      # about one per interval, not one per tick
    assert any(a.kind == "GAS_MONITORING_UNAVAILABLE" and a.state == "active" for a in edge.store.open_alerts())


def test_a_lasting_condition_becomes_one_event(edge, clock):
    for _ in range(45):
        climate(edge, clock, 29.0, 50.0)
        edge.tick()
    events = edge.store.events()
    assert [e["condition_id"] for e in events] == ["too_warm"] and events[0]["ended_utc"] is None
    for _ in range(15):    # long enough for the step back to stop looking like a spike
        climate(edge, clock, 24.0, 50.0)
        edge.tick()
    assert edge.store.events()[0]["ended_utc"] is not None


def test_a_short_blip_is_not_an_event(edge, clock):
    for t in [29.0] * 10 + [24.0] * 40:
        climate(edge, clock, t, 50.0)
        edge.tick()
    assert edge.store.events() == []


def test_restart_closes_old_alerts_but_keeps_them_waiting(edge, clock, inv, policy, db, spy):
    gas(edge, clock, 0.4, 0.4, 0.4)
    again = Edge(inv, policy, db, clock=clock, outputs=Outputs([spy]))
    alert = next(a for a in again.store.open_alerts() if a.kind == "GAS_RESPONSE_ELEVATED")
    assert alert.state == "cleared" and alert.needs_attention
    again.store.close()


def test_only_one_edge_process_per_database(db):
    with acquire(db):
        with pytest.raises(AlreadyRunning):
            acquire(db)
    acquire(db).close()


# --------------------------------------------------------- connecting sensors

NEW_CHANNEL = """
- device_id: sim-light
  model: SIM-LIGHT
  driver: {driver}
  zone_id: living
  interval_s: 1
  options: {options}
  channels:
    - channel_id: living.light
      measurand: illuminance
      unit: lux
      range: [0, 2000]
      resolution: 1
      calibration: factory
      may_claim: [illuminance]
"""


def with_device(tmp_path, policy, driver, options) -> Inventory:
    text = (CONFIG / "inventory.sim.yaml").read_text(encoding="utf-8")
    extra = textwrap.indent(NEW_CHANNEL.format(driver=driver, options=options), "  ")
    path = tmp_path / "inventory.yaml"
    path.write_text(text + extra, encoding="utf-8")
    return load_inventory(path, policy.lexicon)


def test_a_new_simulated_channel_needs_only_yaml(tmp_path, policy, db, clock):
    inv = with_device(tmp_path, policy, "sim", "{signals: {living.light: {base: 300}}}")
    edge = Edge(inv, policy, db, clock=clock, outputs=Outputs([Spy()]))
    edge.handle(Delivery("sim-light", clock.mono_ns(), edge._drivers["sim-light"].read()))
    assert edge.store.recent("living.light", clock.boot_id, 1)[0].value == 300
    edge.store.close()


def test_a_new_protocol_needs_only_one_driver_file(tmp_path, policy, db, clock, monkeypatch):
    folder = tmp_path / "drivers"
    folder.mkdir()
    (folder / "my_light.py").write_text(textwrap.dedent("""
        from copilot.contracts import RawReading
        from copilot.sensors.base import BaseDriver

        class Driver(BaseDriver):
            def read(self):
                return [RawReading(channel_id=c.channel_id, value=self.config.options["level"]) for c in self.config.channels]
    """), encoding="utf-8")
    monkeypatch.setattr(drivers_pkg, "__path__", [*drivers_pkg.__path__, str(folder)])
    inv = with_device(tmp_path, policy, "my_light", "{level: 42}")
    edge = Edge(inv, policy, db, clock=clock, outputs=Outputs([Spy()]))
    edge.handle(Delivery("sim-light", clock.mono_ns(), edge._drivers["sim-light"].read()))
    row = edge.store.recent("living.light", clock.boot_id, 1)[0]
    assert row.value == 42 and row.origin is Origin.LIVE
    edge.store.close()


def test_unknown_driver_is_a_clear_error():
    with pytest.raises(LookupError, match="sensors/drivers/nope.py"):
        registry.driver_class("nope")


def test_faults_are_never_injected_into_a_real_sensor(edge, clock, db):
    edge._channels["living.gas"].origin = Origin.LIVE
    before = edge._drivers["sim-gas-living"]._active.copy()
    with Store(db) as s:
        s.db.execute("INSERT INTO dev_injections (channel_id, kind, value, duration_s, ts_utc)"
                     " VALUES ('living.gas', 'step', 0.3, 30, 'x')")
    edge.tick()
    assert edge._drivers["sim-gas-living"]._active == before
