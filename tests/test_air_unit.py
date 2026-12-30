"""Central air units: each rule fires on the fault it is for and stays quiet on a unit that behaves."""

import csv
from typing import get_args

import pytest
from conftest import CONFIG, History
from fastapi.testclient import TestClient
from test_engineer import CODE, ago
from test_work import BRICK

from copilot.api import engineer
from copilot.api.app import create_app, create_building
from copilot.api.twin import AIR, brick
from copilot.api.work import Caretaker
from copilot.contracts import AirUnitDesign, BuildingConfig, Investigation, Inventory
from copilot.contracts.work import Specialist
from copilot.policy import load_building, load_inventory
from copilot.quality import air_unit
from copilot.store import home_db

DESIGN = AirUnitDesign(damper_min=0.2, free_cooling_below_c=16)
FINE = {"supply": 13.0, "supply_set": 13.0, "outdoor": 30.0, "mixed": 25.0, "return": 24.0, "fan": 1.0, "cooling": 0.6, "heating": 0.0, "damper": 0.2}


def day(hours=6.0, **change):
    return [{"at": float(m), **FINE, **change} for m in range(0, int(hours * 60), 10)]


def signs(policy, found, design=DESIGN):
    return {b.sign for b in air_unit.check(found, design, policy.air_unit)}


def test_a_unit_that_behaves_breaks_no_rule(policy):
    assert signs(policy, day()) == set()
    assert signs(policy, day(cooling=0.0, supply=12.0, mixed=11.0, outdoor=11.0, damper=1.0)) == set()        # free cooling
    assert signs(policy, day(cooling=0.0, heating=0.5, supply=22.0, supply_set=22.0, mixed=15.0, outdoor=0.0, damper=0.2)) == set()


@pytest.mark.parametrize("change, sign", [
    ({"cooling": 0.0, "supply": 32.0}, "heats_alone"),
    ({"cooling": 0.0, "supply": 18.0}, "cools_alone"),
    ({"supply": 30.0}, "warmer_while_cooling"),
    ({"supply": 25.5}, "no_cooling"),
    ({"cooling": 1.0, "supply": 18.0}, "cooling_not_enough"),
    ({"cooling": 0.0, "heating": 0.8, "supply": 15.0}, "colder_while_heating"),
    ({"cooling": 0.0, "heating": 0.8, "supply": 26.0}, "no_heat"),
    ({"cooling": 0.0, "heating": 1.0, "supply": 30.0, "supply_set": 35.0}, "heating_not_enough"),
    ({"heating": 0.4}, "heats_and_cools"),
    ({"mixed": 35.0}, "mix_impossible"),
    ({"outdoor": 10.0, "mixed": 22.0, "damper": 1.0}, "too_little_outdoor_air"),
    ({"outdoor": 10.0, "mixed": 13.0, "damper": 1.0}, "outdoor_a_little_off"),
    ({"outdoor": 10.0, "mixed": 14.0}, "too_much_outdoor_air"),
    ({"damper": 0.6, "mixed": 27.0}, "damper_open_in_vain"),
    ({"outdoor": 12.0, "mixed": 21.6}, "damper_not_used"),
])
def test_each_rule_sees_its_own_fault(policy, change, sign):
    assert sign in signs(policy, day(**change))


def test_a_rule_counts_only_after_the_start_and_when_it_is_broken_for_an_hour(policy):
    r = policy.air_unit
    wrong = day(hours=(r.settle_min + r.hold_min) / 60, supply=30.0)
    assert "warmer_while_cooling" in signs(policy, wrong)
    assert signs(policy, wrong[:-1]) == set()
    assert not air_unit.judged(day(hours=1), r) and air_unit.judged(day(), r)
    assert signs(policy, day(supply=30.0, fan=0.0)) == set() and signs(policy, day(supply=30.0, occupied=0.0)) == set()


def test_a_missing_point_only_silences_its_own_rules(policy):
    found = [{k: v for k, v in x.items() if k not in ("outdoor", "return", "damper", "supply_set", "heating")} for x in day(cooling=0.0, supply=32.0)]
    assert signs(policy, found) == {"heats_alone", "same_amount", "no_heating_coil"}


def test_what_is_usual_for_this_unit_can_be_learned_from_good_days(policy):
    good = [day(cooling=0.0, supply=x, mixed=20.0, outdoor=10.0, damper=1.0) for x in (18.4, 18.5, 18.6)]
    good = [[{**x, "mixed": 10.0, "supply": x["supply"] - 10} for x in d] for d in good]
    learned = air_unit.learn(good, DESIGN, policy.air_unit)
    assert learned["coils_off"].usual_c == -1.5 and learned["full_open"].usual_c == 0
    known = DESIGN.model_copy(update=learned)
    off = day(cooling=0.0, supply=9.7, mixed=10.0, outdoor=10.0, damper=1.0)
    assert signs(policy, off) == set() and "heats_alone" in signs(policy, off, known)


def test_averages_skip_what_was_not_read():
    rows = [(0, {"a": 1.0, "b": None}), (1, {"a": 3.0, "b": None}), (10, {"a": 5.0, "b": 2.0})]
    assert air_unit.steps(rows, 10) == [{"at": 0, "a": 2.0}, {"at": 10, "a": 5.0, "b": 2.0}]


# ------------------------------------------------------------------ in the app

POINTS = {k: "state" if k == "fan" else "pct" if k in ("cooling", "heating", "damper") else "degC" for k in FINE}
RANGE = {"state": [0, 1], "pct": [0, 100], "degC": [-40, 80]}


def inventory(**unit):
    channels = [{"channel_id": f"ahu.{k}", "label": k, "measurand": "air_unit_point", "unit": u, "range": RANGE[u], "resolution": 0.1,
                 "spike": None, "calibration": "factory", "may_claim": ["air_unit_point"]} for k, u in POINTS.items()]
    return Inventory.model_validate({
        "site_id": "test", "emergency_number": "112", "outputs": [{"kind": "console"}], "zones": {"roof": {"label": "Roof"}},
        "devices": [{"device_id": "ahu", "model": "Recording", "driver": "replay", "zone_id": "roof", "interval_s": 10, "options": {"speed": 60}, "channels": channels}],
        "air_units": [{"unit_id": "ahu-1", "zone_id": "roof", "label": "central air unit", "speed": 60, "design": DESIGN.model_dump(),
                       "points": {k: f"ahu.{k}" for k in POINTS}, **unit}]})


class Plant:
    def __init__(self, policy, clock, folder):
        self.clock = clock
        self.store = History(home_db("roof", folder), inventory(), clock)
        config = BuildingConfig.model_validate({"name": "Test", "homes": {"roof": {"label": "Roof", "inventory": "x.yaml"}}})
        self.building = create_building(config, policy, [], folder, clock)
        self.home, self.keeper = self.building.homes["roof"], Caretaker(self.building)

    def run(self, hours, **change):
        for _ in range(int(hours * 6)):                     # ten minutes of the unit are ten seconds here
            self.clock.now_s += 10
            for k, v in {**FINE, **change}.items():
                self.store.add(f"ahu.{k}", v * (100 if POINTS[k] == "pct" else 1))
        self.store.beat()

    def orders(self):
        with self.home.service.open() as s:
            return s.work_orders()


@pytest.fixture
def plant(policy, clock, tmp_path):
    return Plant(policy, clock, tmp_path)


def test_a_fault_becomes_a_work_order_that_names_the_part_and_the_readings(plant):
    plant.run(6)
    assert engineer.faults(plant.home) == []
    plant.run(6, supply=30.0, cooling=1.0)
    (f,) = [f for f in engineer.faults(plant.home) if f["kind"] == "air_unit_wrong"]
    assert f["equipment_id"] == "ahu-1" and "cooling valve" in f["detail"]
    plant.keeper.look()
    plant.keeper.look()
    (o,) = plant.orders()
    found = Investigation.model_validate(o["found"])
    assert found.causes[0].cause == "heating_valve" and all(x.by == "air" for x in found.findings)
    assert all(x.readings and x.readings[0] < x.readings[1] for x in found.findings)


def test_a_repair_counts_only_after_a_whole_good_day_of_the_unit(plant):
    plant.run(6, supply=30.0, cooling=1.0)
    plant.keeper.look()
    plant.keeper.look()
    (o,) = plant.orders()
    plant.keeper.approve(plant.home, o["id"])
    plant.keeper.done(plant.home, o["id"], "heating_valve", "")
    done = plant.store.store.db.execute
    with plant.store.store.transaction():
        done("UPDATE work_orders SET updated_utc = ?", (ago(seconds=600),))             # ten hours of the unit
    plant.run(10)
    plant.keeper.look()
    assert plant.orders()[0]["result"] is None                                   # no fault is seen, but that is too early to say
    with plant.store.store.transaction():
        done("UPDATE work_orders SET updated_utc = ?", (ago(seconds=1500),))
    plant.run(15)
    plant.keeper.look()
    assert plant.orders()[0]["result"] == "fixed"


def test_the_equipment_page_shows_the_unit_to_staff_only(plant, policy):
    plant.run(6, supply=30.0, cooling=1.0)
    web = TestClient(create_app(plant.building, policy, [], passcode=CODE))
    assert web.get("/api/building/air-units").status_code == 401
    web.post("/api/session", json={"passcode": CODE})
    (home,) = web.get("/api/building/air-units").json()
    (unit,) = home["units"]
    assert unit["running"] and unit["judged"] and not unit["learned"] and any("too warm" in b for b in unit["broken"])
    assert {p["point"]: p["value"] for p in unit["points"]}["cooling"] == 100


def test_the_unit_is_in_the_building_model(plant):
    text = brick(plant.building)
    assert "a brick:Air_Handling_Unit" in text and "a brick:Mixed_Air_Temperature_Sensor" in text


@pytest.mark.parametrize("change", [{"speed": 30}, {"zone_id": "cellar"}, {"points": {"supply": "ahu.supply"}},
                                    {"points": {k: "ahu.fan" if k == "cooling" else f"ahu.{k}" for k in POINTS if k != "fan"} | {"fan": "ahu.cooling"}}])
def test_a_wrong_air_unit_is_refused_at_once(change):
    with pytest.raises(ValueError):
        inventory(**change)


def test_every_class_of_an_air_unit_exists_in_brick():
    assert set(AIR.values()) <= BRICK


def test_the_recording_in_the_repository_shows_its_stuck_damper(policy, monkeypatch):
    monkeypatch.setenv("COPILOT_HOMES_FILE", "homes.air-unit.yaml")
    inv = load_inventory(CONFIG / load_building(CONFIG).homes["air-unit"].inventory, policy.lexicon)
    (unit,), rows = inv.air_units, {}
    with open(CONFIG.parent / inv.devices[0].options["path"], encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            point = r["channel_id"].removeprefix("ahu.")
            rows.setdefault(float(r["t_s"]) / 60, {})[point] = float(r["value"]) / (100 if point in ("cooling", "damper") else 1)
    found = air_unit.steps(sorted(rows.items()), policy.air_unit.step_min)
    assert "too_little_outdoor_air" in signs(policy, found, unit.design)


def test_residents_never_hear_of_the_points_of_an_air_unit(policy):
    q = policy.lexicon.quantities["air_unit_point"]
    assert not q.unavailable_reason and not q.terms and not q.hints      # not in their list of limits, and no question leads to it


def test_the_work_page_has_a_name_for_every_specialist():
    page = (CONFIG.parent / "src/copilot/api/web/dashboard/work.js").read_text(encoding="utf-8")
    names = next(line for line in page.splitlines() if line.startswith("const WHO"))
    assert all(f"{who}: " in names for who in get_args(Specialist))
