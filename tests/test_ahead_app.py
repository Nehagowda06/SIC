"""Auto that plans ahead: only for pretend equipment, only inside the saved range, and never in the way of a gas alert."""

import threading
from types import SimpleNamespace

import pytest
from conftest import CONFIG
from fastapi.testclient import TestClient

from copilot.api.app import create_app, create_building
from copilot.contracts import Inventory
from copilot.edge.ahead import Planner
from copilot.edge.auto import Reading
from copilot.edge.climate import GAS, ClimateWorker, Thermostat
from copilot.edge.collector import Edge
from copilot.edge.outputs import Outputs
from copilot.policy import load_building, load_inventory
from copilot.sensors.drivers import house
from copilot.store import ApiStore, EdgeStore, home_db
from copilot.store.clock import utc_now

STEP = 1800


@pytest.fixture
def studio(policy):
    return load_inventory(CONFIG / "inventory.ahead-studio.yaml", policy.lexicon)


class World:
    """The pretend room, its planner and the real thermostat, with a clock that we turn."""

    def __init__(self, inv, policy, tmp_path):
        self.t = 1767330000.0 // STEP * STEP + 5
        wall = lambda: self.t                                                                 # noqa: E731
        self.room = house.Driver(inv.devices[0], now=wall, wall=wall)
        self.control = inv.controls[0]
        rules = policy.ahead.model_copy(update={"slow_steps": [48], "lag_steps": [1], "habit_rounds": 1})      # quicker, for tests
        self.planner = Planner(self.control, self.room, rules, threading.Event(), wall=wall)
        self.sent, self.gas, self.doubted = [], False, False
        self.profile = policy.default_profile.model_copy(update={"temp_min_c": 20, "temp_max_c": 23})
        world = self

        class Equipment:
            simulated = True

            def apply(self, doing, target):
                world.sent.append((doing, target))
                world.room.push(world.control.channel_id, {"heat": 1.0, "cool": -1.0}.get(doing, 0.0))

            def close(self):
                pass

        class Clock:
            mono_ns = staticmethod(lambda: int(world.t * 1e9))
            utc = staticmethod(lambda: "2027-01-02T10:00:00.000+00:00")

        self.thermostat = Thermostat(self.control, Equipment())
        self.db = str(tmp_path / "home.db")
        self.api, self.store = ApiStore(self.db), EdgeStore(self.db)
        self.store.init_schema()
        self.worker = ClimateWorker([self.thermostat], db=self.db, session_id="s", clock=Clock, temperature=lambda _: self.temp, gas_alert=lambda: self.gas,
                                    stop=threading.Event(), trusted=lambda *_: Reading(None, True, 19.0, 21.0, 20.0, 20.0) if self.doubted else Reading(self.temp),
                                    profile=lambda: self.profile, planners={self.control.control_id: self.planner})

    @property
    def temp(self):
        self.room.push(self.control.channel_id, self.room._push.get(self.control.channel_id, 0.0))         # let the room live up to now
        return round(self.room.temp, 1)

    def go(self, hours: float, every: float = 30.0):
        for _ in range(int(hours * 3600 / every)):
            self.t += every
            self.worker.step(self.store)
            self.planner.work()
            yield self.thermostat.status


@pytest.fixture
def world(studio, policy, tmp_path):
    w = World(studio, policy, tmp_path)
    yield w
    w.store.close()
    w.api.close()


def test_it_keeps_the_saved_range_and_says_why(world):
    world.api.set_auto(True)
    seen = list(world.go(20))
    temps = [s.temp_c for s in seen[240:]]
    assert min(temps) >= 19.8 and max(temps) <= 23
    targets = {t for _, t in world.sent if t is not None}
    assert targets and all(20 <= t <= 23 for t in targets)                   # the standing yes is for this range only
    assert any("planned ahead" in (s.reason or "") and s.doing == "heating" for s in seen)
    (row,) = world.api.day_plans().values()
    assert row["plan"]["low"] == 20 and len(row["plan"]["temp"]) == 48


def test_nothing_is_planned_before_the_tenant_says_yes(world):
    assert all(s.doing == "off" for s in world.go(2))
    assert not world.api.day_plans() and not world.planner.planning


def test_what_a_person_sets_counts_more_and_the_plan_is_gone(world):
    world.api.set_auto(True)
    list(world.go(0.2))
    assert world.api.day_plans()
    world.api.add_setpoint("studio", 25.0)
    *_, last = world.go(0.1)
    assert last.target_c == 25 and not world.api.day_plans() and not world.planner.planning


def test_gas_holds_every_command(world):
    world.api.set_auto(True)
    list(world.go(3))
    world.gas, before = True, len(world.sent)
    assert all(s.doing == "held" and s.reason == GAS for s in world.go(3))
    assert len(world.sent) == before


def test_a_doubted_reading_goes_to_the_usual_auto(world):
    world.api.set_auto(True)
    list(world.go(0.2))
    world.doubted = True
    assert not any("planned ahead" in (s.reason or "") for s in world.go(1))


def test_outside_the_range_the_usual_auto_takes_over(world):
    world.api.set_auto(True)
    list(world.go(0.2))
    world.room.inject("studio.temp", "hold", 17.0, 60)
    *_, last = world.go(0.05)
    assert last.doing == "heating" and "colder than the range" in last.reason


def test_a_new_range_makes_a_new_plan(world):
    world.api.set_auto(True)
    list(world.go(0.2))
    world.profile = world.profile.model_copy(update={"temp_min_c": 21.5, "temp_max_c": 24})
    list(world.go(0.1))
    (row,) = world.api.day_plans().values()
    assert row["plan"]["low"] == 21.5 and min(row["plan"]["temp"][6:]) >= 21.3


def test_a_planner_that_breaks_leaves_auto_alone(world, monkeypatch):
    world.api.set_auto(True)
    monkeypatch.setattr("copilot.edge.ahead.learn", lambda *a: None)
    assert not any("planned ahead" in (s.reason or "") for s in world.go(2))


def test_a_long_gap_means_learning_again(world):
    world.api.set_auto(True)
    list(world.go(0.2))
    world.t += 5 * 3600
    world.planner.work()
    assert world.planner._room is None and world.planner.now(21.0) is None


# ------------------------------------------------------- never for anything real

def test_real_equipment_or_a_real_sensor_is_refused(studio, policy, db, clock, monkeypatch):
    class Real:
        def __init__(self, config):
            pass

        def close(self):
            pass

    with monkeypatch.context() as m:
        m.setattr("copilot.controls.sim.Driver", Real)
        with pytest.raises(ValueError, match="real equipment must not follow"):
            Edge(studio, policy, db, clock=clock, outputs=Outputs([]))
        from copilot.edge.ahead import refuse
        with pytest.raises(ValueError, match="simulated equipment only"):
            refuse(studio.controls[0], False, True, object())
        with pytest.raises(ValueError, match="simulated equipment only"):
            refuse(studio.controls[0], True, False, object())


def test_it_needs_a_room_with_weather(studio, policy, db, clock):
    plain = studio.model_dump()
    plain["devices"][0] |= {"driver": "sim", "options": {"signals": plain["devices"][0]["options"]["signals"]}}
    with pytest.raises(ValueError, match="weather"):
        Edge(Inventory.model_validate(plain), policy, db, clock=clock, outputs=Outputs([]))


def test_no_real_inventory_plans_ahead(policy):
    for file in CONFIG.glob("inventory*.yaml"):
        inv = load_inventory(file, policy.lexicon)
        assert not any(c.plan_ahead for c in inv.controls) or file.name == "inventory.ahead-studio.yaml"


# ------------------------------------------------------- the pretend room

def test_the_pretend_room_warms_cools_and_says_it_is_simulated(studio):
    t = [1767330000.0]
    d = house.Driver(studio.devices[0], now=lambda: t[0], wall=lambda: t[0])
    assert d.origin.value == "sim" and len(d.before(21, STEP, t[0])["temp"]) >= 20 * 48
    start = d.read()[0].value
    d.push("studio.temp", 0.02)
    t[0] += 1800
    warm = d.read()[0].value
    assert warm > start + 1
    d.push("studio.temp", 0.0)
    t[0] += 6 * 3600
    assert d.read()[0].value < warm - 1


def test_a_start_without_a_reading_forgets_nothing(world):
    world.planner.work()                                       # the planner is up before the first reading
    world.api.set_auto(True)
    list(world.go(0.1))
    assert len(world.planner._rows["at"]) >= 20 * 48 and world.planner._room is not None and world.planner.planning


def test_auto_off_and_on_again_makes_a_plan_at_once(world):
    world.api.set_auto(True)
    list(world.go(0.1))
    world.api.set_auto(False)
    list(world.go(0.05))
    assert not world.planner.planning
    world.api.set_auto(True)
    list(world.go(0.05))
    assert world.planner.planning and world.api.day_plans()


def test_only_the_screen_of_the_home_sees_the_plan_and_not_during_gas(policy, studio, monkeypatch, tmp_path):
    monkeypatch.setenv("COPILOT_HOMES_FILE", "homes.ahead.yaml")
    config = load_building(CONFIG)
    for home in config.homes:
        with EdgeStore(home_db(home, tmp_path)) as s:
            s.init_schema()
            if home == "flat-102":
                s.keep_plan(control_id="studio-heater", zone_id="studio", plan={"step_s": STEP, "temp": [20.0]}, session_id="s", ts_utc=utc_now())
    building = create_building(config, policy, [], tmp_path)
    service = building.homes["flat-102"].service
    monkeypatch.setattr(service, "edge", lambda s: SimpleNamespace(inventory=studio, running=True, session_id="s"))
    shown = lambda: service.day_plans()[0]["plan"]                                            # noqa: E731
    assert shown() is None                                                                    # Auto is off
    with service.open() as s:
        s.set_auto(True)
    assert shown()["temp"] == [20.0]
    monkeypatch.setattr(service, "switching_held", lambda: True)
    assert shown() is None
    monkeypatch.setattr(service, "switching_held", lambda: False)
    monkeypatch.setattr(service, "edge", lambda s: SimpleNamespace(inventory=studio, running=False, session_id="s"))
    assert shown() is None                                                                    # an old plan is no plan

    web = TestClient(create_app(building, policy, [], passcode="a-test-code"))
    assert web.get("/api/home/ahead").status_code == 401
    web.post("/api/session", json={"passcode": "a-test-code"})
    assert web.get("/api/home/ahead").status_code in (401, 403)                               # staff are not a screen of the home
    building.close()
