"""The Engineer pages: every fault is found once, with its cause, and nothing private is in them."""

import re
from datetime import datetime, timedelta, timezone

import pytest
from conftest import CONFIG, History
from fastapi.testclient import TestClient

from copilot.api import engineer
from copilot.api.app import create_app, create_building
from copilot.contracts import BuildingConfig
from copilot.policy import load_building, load_inventory
from copilot.policy.needs import NO_HELP
from copilot.store import home_db

CODE = "test-passcode"


@pytest.fixture
def home(policy, clock, tmp_path):
    config = BuildingConfig(name="Test house", homes={"flat-101": load_building(CONFIG).homes["flat-101"]})
    stores = {}
    for name, inventory in (("flat-101", config.homes["flat-101"].inventory), ("flat-101.kit", "inventory.board-kit.yaml")):
        h = stores[name] = History(home_db(name, tmp_path), load_inventory(CONFIG / inventory, policy.lexicon), clock)
        for c in h.inv.channels:
            h.add(c.channel_id, {"air_temperature": 24.0, "relative_humidity": 50.0}.get(c.measurand, 1.0 if c.unit else 0.0),
                  flags=["UNCALIBRATED"] if c.calibration == "none" else ())
    building = create_building(config, policy, [], tmp_path, clock, boards=True)
    yield building, stores
    for s in stores.values():
        s.store.close()
    building.close()


def found(building):
    return [f["kind"] for f in engineer.faults(building.homes["flat-101"])]


def ago(**kw):
    return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat(timespec="milliseconds")


def test_a_home_that_works_has_only_things_to_do_later(home):
    faults = engineer.faults(home[0].homes["flat-101"])
    assert faults and {f["kind"] for f in faults} == {"not_calibrated"} and {f["level"] for f in faults} == {4}


def test_a_silent_sensor_is_a_fault_with_its_place_its_time_and_what_to_check(home, clock):
    building, stores = home
    clock.now_s += 60
    stores["flat-101"].beat()
    for c in stores["flat-101"].inv.channels:
        if c.channel_id != "living.rh":
            stores["flat-101"].add(c.channel_id, 24.0)
    f = next(f for f in engineer.faults(building.homes["flat-101"]) if f["kind"] == "sensor_silent")
    assert (f["level"], f["channel_id"], f["since_s"]) == (2, "living.rh", 60)
    assert "Living room" in f["where"] and f["causes"] and f["steps"]


def test_a_blind_gas_sensor_comes_first_and_never_says_that_there_is_no_gas(home, clock):
    building, stores = home
    clock.now_s += 60
    stores["flat-101"].beat()
    for c in stores["flat-101"].inv.channels:
        if not c.hazard:
            stores["flat-101"].add(c.channel_id, 24.0)
    f = engineer.faults(building.homes["flat-101"])[0]
    assert (f["kind"], f["level"]) == ("gas_blind", 1) and "nothing about whether there is gas" in f["means"]


@pytest.mark.parametrize("flag, kind", [("STUCK", "stuck"), ("DRIFT_CANDIDATE", "drift"), ("OUT_OF_RANGE", "out_of_range"), ("SPIKE", "spike")])
def test_every_check_that_fails_is_its_own_kind_of_fault(home, clock, flag, kind):
    building, stores = home
    clock.now_s += 1
    stores["flat-101"].add("bedroom.temp", 24.0, flags=[flag])
    assert kind in found(building)


def test_an_edge_process_that_stopped_is_one_fault_and_not_one_for_each_sensor(home, clock):
    clock.now_s += 600
    faults = engineer.faults(home[0].homes["flat-101"])
    assert [f["kind"] for f in faults] == ["edge_stopped"] and faults[0]["since_s"] == 600


def test_a_board_that_is_off_is_one_fault_beside_the_gas_alarm(home, clock):
    building, stores = home
    building.homes["flat-101"].choose("kit")
    clock.now_s += 600
    stores["flat-101.kit"].beat()
    kinds = found(building)
    assert kinds.count("board_silent") == 1 and "gas_blind" in kinds and "sensor_silent" not in kinds
    assert "wire" not in " ".join(c for f in engineer.faults(building.homes["flat-101"]) for c in f["causes"])


def test_equipment_that_does_not_help_or_answer_is_a_fault(home):
    building, stores = home
    building.homes["flat-101"].service.set_climate("living", 22.0)
    log = stores["flat-101"].store.db
    row = "INSERT INTO climate_log (control_id, zone_id, doing, target_c, temp_c, reason, session_id, ts_utc) VALUES ('ac', 'living', ?, 22.0, 26.0, ?, 's1', ?)"
    log.execute(row, ("cooling", NO_HELP, ago(minutes=20)))
    assert "equipment_no_help" in found(building)
    log.execute(row, ("failed", "It did not answer.", ago(minutes=1)))
    assert "equipment_failed" in found(building) and "equipment_no_help" not in found(building)


def test_run_time_counts_only_what_is_known():
    now = datetime.now(timezone.utc)
    rows = [{"doing": d, "ts_utc": (now - timedelta(minutes=m)).isoformat()} for d, m in
            (("cooling", 100), ("cooling", 90), ("idle", 80), ("cooling", 30))]
    minutes = lambda r: [(round(a / 60), round(b / 60)) for a, b in r]  # noqa: E731
    assert minutes(engineer.runs(rows, ("cooling",), 86400, now)) == [(100, 80), (30, 0)]
    assert minutes(engineer.runs(rows, ("cooling",), 3600, now)) == [(30, 0)]
    assert minutes(engineer.runs(rows, ("cooling",), 86400, now, 600)) == [(100, 80), (30, 10)]     # the edge process stopped 10 minutes ago


def test_the_pages_answer_and_hold_no_question_of_a_tenant(home, policy):
    building, _ = home
    app = create_app(building, policy, [], passcode=CODE)
    c = TestClient(app)
    c.post("/api/session", json={"passcode": CODE})
    TestClient(app).post("/api/home/ask", json={"question": "How warm is it near the zebra?"})
    pages = [c.get(p) for p in ("/api/building/faults", "/api/building/sensors", "/api/building/equipment", "/api/building/system", "/api/ai")]
    assert all(p.status_code == 200 and "zebra" not in p.text for p in pages)
    assert pages[4].json()["answers"] == 1
    assert pages[1].json()[0]["sensors"][0]["used"] == 1.0
    assert pages[3].json()["homes"][0]["edge"] == "running"


def test_every_step_that_names_a_page_names_one_that_exists(policy):
    web = CONFIG.parent / "src/copilot/api/web/dashboard"
    script = "".join((web / name).read_text(encoding="utf-8") for name in ("app.js", "engineer.js", "upkeep.js"))
    for k in policy.faults.values():
        for text in (*k.steps, *(k.board.steps if k.board else ())):
            for name in re.findall(r"the page (\w+)", text):
                assert f'"{name}"' in script, (name, text)


def test_live_readings_have_their_unit_and_a_lost_sensor_has_no_number(home, clock):
    building, stores = home
    rooms = {r["zone_label"]: r for r in engineer.live(building.homes["flat-101"].service)}
    t = next(x for x in rooms["Living room"]["sensors"] if x["quantity"] == "air_temperature")
    assert (t["value"], t["unit"]) == (24.0, "°C")
    assert rooms["Living room"]["dew_point"] == 12.9                 # 24 °C and 50%, by the Magnus formula
    clock.now_s += 60
    stores["flat-101"].beat()
    rooms = {r["zone_label"]: r for r in engineer.live(building.homes["flat-101"].service)}
    assert all(x["value"] is None for x in rooms["Living room"]["sensors"]) and rooms["Living room"]["dew_point"] is None
