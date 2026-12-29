"""Temperature control. A person sets it, the edge process switches it, and never while gas is suspected."""

import pytest
from conftest import CONFIG
from test_collector import edge, gas, spy  # noqa: F401  (fixtures and a helper)

from copilot.contracts import ControlConfig, Inventory, Origin
from copilot.edge.climate import GAS, UNKNOWN, Thermostat
from copilot.edge.collector import Edge
from copilot.edge.outputs import Outputs
from copilot.policy import load_inventory
from copilot.policy.needs import NO_HELP
from copilot.sensors.sim import MOST_MOVED_C
from copilot.store import ApiStore


class Recorder:
    def __init__(self):
        self.sent, self.broken = [], False

    def apply(self, doing, target):
        if self.broken:
            raise OSError("no answer")
        self.sent.append(doing)

    def close(self):
        pass


def thermostat(can=("cool", "heat"), **kw):
    t = Thermostat(ControlConfig(control_id="ac", zone_id="z", driver="sim", channel_id="t", can=list(can), **kw), Recorder())
    return t, t.driver


def test_cools_until_the_target_then_rests():
    t, sent = thermostat(min_switch_s=0)
    assert t.update(24, 26, False, 0).doing == "cooling"
    assert t.update(24, 24.2, False, 10) is None              # keeps going until it reaches the target
    assert t.update(24, 24.0, False, 20).doing == "idle"
    assert t.update(24, 24.4, False, 30) is None              # inside the dead band: no switching
    assert t.update(24, 24.6, False, 40).doing == "cooling"
    assert sent.sent == ["cool", "off", "cool"]


def test_heats_only_if_it_can():
    assert thermostat()[0].update(24, 20, False, 0).doing == "heating"
    assert thermostat(can=["cool"])[0].update(24, 20, False, 0).doing == "idle"


def test_a_compressor_rests_between_starts():
    t, sent = thermostat(min_switch_s=180)
    t.update(24, 26, False, 0)
    t.update(24, 24, False, 60)
    assert t.update(24, 26, False, 100) is None and sent.sent == ["cool", "off"]
    assert t.update(24, 26, False, 181).doing == "cooling"


@pytest.mark.parametrize("before, target, temp", [(None, 24, 28), ("cool", 24, 28), ("cool", None, 28), ("cool", 30, 25)])
def test_nothing_is_sent_while_gas_is_suspected(before, target, temp):
    """Not even "off": the switch itself can spark."""
    t, sent = thermostat(min_switch_s=0)
    if before:
        t.update(24, 28, False, 0)
    n = len(sent.sent)
    for s in range(1, 700, 7):
        t.update(target, temp, True, s)
    assert t.status.doing == "held" and t.status.reason == GAS and len(sent.sent) == n


def test_without_a_temperature_it_switches_off_and_says_why():
    t, sent = thermostat()
    t.update(24, 28, False, 0)
    new = t.update(24, None, False, 5)
    assert new.doing == "idle" and new.reason == UNKNOWN and sent.sent == ["cool", "off"]


def test_equipment_that_does_not_answer_is_reported_and_tried_again():
    t, sent = thermostat()
    sent.broken = True
    assert t.update(24, 28, False, 0).doing == "failed"
    sent.broken = False
    assert t.update(24, 28, False, 5) is None                 # not hammered every second
    assert t.update(24, 28, False, 31).doing == "cooling"


def test_it_says_so_when_the_room_does_not_follow():
    t, _ = thermostat(helps_within_s=600)
    said = [t.update(24, temp, False, at) or t.status for at, temp in ((0, 30), (500, 29.8), (601, 29.8), (700, 29.2), (1200, 28.9))]
    assert [s.reason for s in said] == [None, None, NO_HELP, None, None] and said[2].doing == "cooling"      # it goes on trying
    t, _ = thermostat(helps_within_s=600)
    assert all((t.update(24, 30 - at / 600, False, at) or t.status).reason is None for at in range(0, 3000, 100))


def test_short_pauses_do_not_hide_equipment_that_does_not_help():
    """Auto may stop and start while it doubts a reading. Only the time it really ran counts."""
    t, _ = thermostat(helps_within_s=600)
    said = [(t.update(24 if at % 400 < 300 else None, 17.0, False, at) or t.status).reason for at in range(0, 1200, 10)]
    assert NO_HELP in said and said.index(NO_HELP) * 10 >= 600
    # The same pauses, but the room warms a little each time it runs, and cools a little in between.
    t, _ = thermostat(helps_within_s=600)
    temp = 17.0
    for at in range(0, 3000, 10):
        on = at % 400 < 300
        temp += 0.012 if on else -0.012
        assert (t.update(24 if on else None, round(temp, 2), False, at) or t.status).reason != NO_HELP
    # After a long rest it starts to count again.
    t, _ = thermostat(helps_within_s=600)
    for at, target in ((0, 24), (500, 24), (510, None), (1200, None), (1210, 24), (1400, 24)):
        t.update(target, 17.0, False, at)
    assert t.status.reason is None


def test_switched_off_by_a_person():
    t, sent = thermostat()
    t.update(24, 28, False, 0)
    assert t.update(None, 28, False, 5).doing == "off" and sent.sent == ["cool", "off"]


# ------------------------------------------------------------- inside the edge process

def room(edge, clock, temp):  # noqa: F811
    from test_collector import climate
    climate(edge, clock, temp, 50.0)


def test_a_set_temperature_reaches_the_equipment_and_the_log(edge, clock, db):  # noqa: F811
    room(edge, clock, 27.0)
    with ApiStore(db) as s:
        s.add_setpoint("living", 24)
    edge.climate.step(edge.store)
    now = edge.store.climate()["living"]
    assert (now["doing"], now["target_c"], now["temp_c"]) == ("cooling", 24, 27.0)
    n = len(edge.store.climate_log())
    edge.climate.step(edge.store)
    assert len(edge.store.climate_log()) == n                 # only changes are written


def test_a_gas_alert_stops_all_switching(edge, clock, db):  # noqa: F811
    room(edge, clock, 27.0)
    gas(edge, clock, 0.4, 0.4, 0.4)
    room(edge, clock, 27.0)
    with ApiStore(db) as s:
        s.add_setpoint("living", 20)
    living = edge.climate.thermostats[0]
    living.driver = Recorder()
    edge.climate.step(edge.store)
    edge.climate.finish()                                      # not even when the process ends
    assert edge.store.climate()["living"]["doing"] == "held" and living.driver.sent == []


def test_a_person_who_smells_gas_stops_all_switching_too(edge, clock, db):  # noqa: F811
    with ApiStore(db) as s:
        report = s.add_message(kind="smell", zone_id=None, text="I smell gas", urgent=True, context=[])
        s.add_setpoint("living", 20)
        room(edge, clock, 27.0)
        edge.climate.step(edge.store)
        assert edge.store.climate()["living"]["doing"] == "held"
        s.set_message_state(report, "done")                    # the manager closed it
    edge.climate.step(edge.store)
    assert edge.store.climate()["living"]["doing"] == "cooling"


def test_an_old_reading_does_not_steer(edge, clock, db):  # noqa: F811
    room(edge, clock, 27.0)
    with ApiStore(db) as s:
        s.add_setpoint("living", 24)
    clock.now_s += 60
    edge.climate.step(edge.store)
    assert edge.store.climate()["living"]["reason"] == UNKNOWN


def test_the_simulated_room_really_cools(inv):
    from copilot.controls import create
    from copilot.sensors.sim import Driver
    t = [0.0]
    device = next(d for d in inv.devices if d.device_id == "sim-climate-living")
    sensor = Driver(device, now=lambda: t[0], sleep=lambda s: None)
    ac = create(inv.control_of("living"))
    ac.attach(sensor)
    first = sensor.read()[0].value
    ac.apply("cool", 20)
    for _ in range(120):
        t[0] += 1
        sensor.read()
    assert 2.4 < first - sensor.read()[0].value < 3.6          # 1.5 degrees a minute, for two minutes
    for _ in range(60):                  # held on for an hour: a room is not a freezer
        t[0] += 60
        sensor.read()
    assert first - sensor.read()[0].value < MOST_MOVED_C + 1


# ------------------------------------------------------------------------- switches

@pytest.fixture
def flat(policy, db, clock):
    e = Edge(load_inventory(CONFIG / "inventory.sim-flat.yaml", policy.lexicon), policy, db, clock=clock, outputs=Outputs([]))
    clock.now_s += 20
    yield e
    e.store.close()


def test_a_switch_follows_a_person_and_stays_put_during_a_gas_alert(flat, clock, db):
    fan = next(w for w in flat.climate.switches if w.config.switch_id == "living-fan")
    fan.driver = Recorder()
    fan.driver.apply = lambda on: fan.driver.sent.append(on)
    with ApiStore(db) as s:
        s.add_switch_wish("living-fan", True)
        flat.climate.step(flat.store)
        assert s.switches()["living-fan"]["doing"] == "on" and fan.driver.sent == [True]
        gas(flat, clock, 0.4, 0.4, 0.4)
        s.add_switch_wish("living-fan", False)
        flat.climate.step(flat.store)
        flat.climate.finish()
        assert s.switches()["living-fan"]["doing"] == "held" and fan.driver.sent == [True]


def test_the_simulated_exhaust_fan_dries_the_bathroom(flat, clock, db):
    with ApiStore(db) as s:
        s.add_switch_wish("bathroom-exhaust", True)
    flat.climate.step(flat.store)
    assert flat._drivers["sim-climate-bathroom"]._push["bathroom.rh"] < 0


def test_simulated_equipment_is_refused_beside_real_sensors(policy, db, clock, monkeypatch):
    inv = load_inventory(CONFIG / "inventory.sim-flat.yaml", policy.lexicon)
    monkeypatch.setattr("copilot.sensors.registry.origin_of", lambda name: Origin.LIVE)
    with pytest.raises(ValueError, match="simulated"):
        Edge(inv, policy, db, clock=clock, outputs=Outputs([]))


# ---------------------------------------------------------------------- the inventory

def test_a_control_must_work_from_a_temperature_in_its_own_room(inv):
    data = inv.model_dump(mode="json")
    data["controls"][0]["channel_id"] = "bedroom.temp"
    with pytest.raises(ValueError, match="same room"):
        Inventory.model_validate(data)
    data["controls"][0]["channel_id"] = "living.rh"
    with pytest.raises(ValueError, match="temperature channel"):
        Inventory.model_validate(data)


def test_real_equipment_never_follows_a_simulated_temperature(inv, policy, db, clock, monkeypatch):
    monkeypatch.setattr("copilot.controls.create", lambda config: Recorder())
    with pytest.raises(ValueError, match="must not follow a sim temperature"):
        Edge(inv, policy, db, clock=clock, outputs=Outputs([]))


@pytest.mark.parametrize("name", ["inventory.sim.yaml", "inventory.sim-flat.yaml", "inventory.sim-studio.yaml", "inventory.sim-family.yaml",
                                  "inventory.board-flat.yaml", "inventory.board-studio.yaml", "inventory.board-family.yaml"])
def test_every_simulated_home_starts(name, policy, db, clock):
    e = Edge(load_inventory(CONFIG / name, policy.lexicon), policy, db, clock=clock, outputs=Outputs([]))
    assert e.climate.thermostats
    e.store.close()
