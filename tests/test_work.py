"""The app looks into faults by itself, asks a person before anything happens, and learns only from repairs that worked."""

import re
from datetime import timedelta

import pytest
from conftest import CONFIG, History
from fastapi.testclient import TestClient
from test_engineer import CODE, ago

from copilot.api import work
from copilot.api.app import create_app, create_building
from copilot.api.investigate import rank
from copilot.api.twin import POINT, UNIT, brick
from copilot.api.work import CHECK_AFTER_S, Caretaker, Refused
from copilot.contracts import BuildingConfig, Finding, Investigation
from copilot.policy import load_building, load_inventory
from copilot.policy.needs import NO_HELP
from copilot.store import home_db

VALUES = {"air_temperature": 24.0, "relative_humidity": 50.0}
# Classes looked up in Brick.ttl, release 1.4.4, on 2026-12-30.
BRICK = {"Building", "Zone", "Room", "Sensor_Equipment", "Sensor", "Air_Temperature_Sensor", "Relative_Humidity_Sensor", "CO2_Level_Sensor",
         "PM2.5_Level_Sensor", "Gas_Sensor", "Wall_Air_Conditioner", "Fan", "Exhaust_Fan", "Humidifier", "HVAC_Equipment",
         "Air_Handling_Unit", "Supply_Air_Temperature_Sensor", "Supply_Air_Temperature_Setpoint", "Outside_Air_Temperature_Sensor",
         "Mixed_Air_Temperature_Sensor", "Return_Air_Temperature_Sensor", "Fan_On_Off_Status", "Valve_Command", "Damper_Position_Command",
         "Occupancy_Status", "Electrical_Energy_Usage_Sensor", "Electrical_Meter", "Building_Electrical_Meter"}


class Houses:
    def __init__(self, policy, clock, folder):
        homes = load_building(CONFIG).homes
        config = BuildingConfig(name="Test house", homes={h: homes[h] for h in ("flat-101", "flat-102")})
        self.clock, self.stores, self.skip = clock, {}, set()
        for h in config.homes:
            self.stores[h] = History(home_db(h, folder), load_inventory(CONFIG / config.homes[h].inventory, policy.lexicon), clock)
        self.building = create_building(config, policy, [], folder, clock)
        self.keeper = Caretaker(self.building)
        self.wave = 0

    def live(self, seconds, step=5, **change):
        """Time goes on. A channel in `skip` stays silent, and `change` gives a channel its own value."""
        for _ in range(int(seconds / step)):
            self.clock.now_s += step
            self.wave += 1
            for h, store in self.stores.items():
                store.beat()
                for c in store.inv.channels:
                    if (h, c.channel_id) in self.skip:
                        continue
                    v = change.get(f"{h}/{c.channel_id}", VALUES.get(c.measurand, 1.0 if c.unit else 0.0) + (0.1 * (self.wave % 3) if c.measurand in VALUES else 0))
                    v = v(self.wave) if callable(v) else v
                    store.add(c.channel_id, v, flags=["READ_FAILED"] if v is None else ["UNCALIBRATED"] if c.calibration == "none" else ())

    def look(self, n=2):
        for _ in range(n):
            self.keeper.look()

    def orders(self, home="flat-101"):
        return next(h for h in self.keeper.page()["homes"] if h["home_id"] == home)["orders"]

    def home(self, home="flat-101"):
        return self.building.homes[home]


@pytest.fixture
def houses(policy, clock, tmp_path):
    h = Houses(policy, clock, tmp_path)
    yield h
    for s in h.stores.values():
        s.store.close()
    h.building.close()


def signs(order):
    return {f["sign"] for f in order["found"]["findings"]}


def test_a_home_that_works_gets_no_work(houses):
    houses.live(120)
    houses.look(3)
    assert houses.orders() == []


def test_a_sensor_that_comes_and_goes_points_to_a_wire_and_waits_for_a_person(houses):
    houses.live(300, **{"flat-101/living.rh": lambda n: None if n % 12 > 5 else 50.0})
    houses.live(40, **{"flat-101/living.rh": None})
    houses.look(1)
    assert houses.orders() == []                       # one look is not enough
    houses.look(1)
    (o,) = houses.orders()
    assert (o["state"], o["kind"], o["found"]["causes"][0]["cause"], o["found"]["verdict"]) == ("proposed", "sensor_silent", "loose_wire", "likely")
    assert {"comes_and_goes", "device_fine", "others_fine", "one_home"} <= signs(o)
    houses.look(3)
    assert len(houses.orders()) == 1                   # the same fault never makes a second order


def test_a_whole_sensor_that_stops_at_once_is_not_called_a_loose_wire(houses):
    houses.live(300)
    houses.skip |= {("flat-101", c) for c in ("living.temp", "living.rh")}
    houses.live(60)
    houses.look()
    (o,) = houses.orders()                             # two values, but one sensor and one visit
    assert o["found"]["causes"][0]["cause"] == "broken" and "device_silent" in signs(o)


def test_every_finding_about_a_sensor_names_the_readings_it_rests_on(houses):
    houses.live(300, **{"flat-101/living.rh": lambda n: None if n % 12 > 5 else 50.0})
    houses.live(40, **{"flat-101/living.rh": None})
    houses.look()
    f = next(f for f in houses.orders()[0]["found"]["findings"] if f["sign"] == "comes_and_goes")
    first, last = f["readings"]
    with houses.home().service.open() as s:
        assert first < last and s.count_id_range("living.rh", first, last) > 50


def running(houses, minutes, reason=NO_HELP):
    houses.home().service.set_climate("living", 22.0)
    db = houses.stores["flat-101"].store.db
    unit = houses.stores["flat-101"].inv.control_of("living").control_id
    db.execute("INSERT INTO climate_log (control_id, zone_id, doing, target_c, temp_c, reason, session_id, ts_utc) VALUES (?, 'living', 'cooling', 22.0, 28.0, ?, 's1', ?)",
               (unit, reason, ago(minutes=minutes)))


@pytest.mark.parametrize("change, cause", [
    ({"flat-101/living.temp": lambda n: 28 + 0.1 * (n % 3)}, "no_effect"),
    ({"flat-101/living.temp": lambda n: 28 + n / 150, "flat-101/living.rh": lambda n: 50 + n / 20}, "open_window"),
    ({"flat-101/living.temp": lambda n: 28 + n / 150, **{f"flat-101/{r}.temp": lambda n: 24 + n / 150 for r in ("bedroom", "kitchen", "bathroom")}}, "heat_outside"),
    ({"flat-101/living.temp": 28.0, "flat-101/living.rh": lambda n: 50 + 2 * (n % 3)}, "sensor_wrong"),
])
def test_equipment_that_does_not_help_has_four_different_causes(houses, change, cause):
    houses.live(20 * 60, **change)
    running(houses, 20)
    houses.look()
    o = next(o for o in houses.orders() if o["kind"] == "equipment_no_help")
    assert o["found"]["causes"][0]["cause"] == cause, (o["found"]["causes"], signs(o))
    assert o["due_utc"] > o["created_utc"]


def test_an_edge_process_that_stopped_closes_no_other_order(houses, clock):
    houses.skip.add(("flat-101", "living.rh"))
    houses.live(60)
    houses.look()
    clock.now_s += 600                                 # nothing is heard from any home
    houses.look()
    orders = {o["kind"]: o for o in houses.orders()}
    assert orders["sensor_silent"]["state"] == "proposed"
    assert orders["edge_stopped"]["found"]["causes"][0]["cause"] == "shared"


def later(monkeypatch, seconds):
    now = work.utc_now()
    monkeypatch.setattr(work, "utc_now", lambda: work._after(now, seconds))


def test_a_repair_is_only_a_success_when_the_app_saw_that_the_fault_is_gone(houses, monkeypatch):
    houses.skip.add(("flat-101", "living.rh"))
    houses.live(60)
    houses.look()
    home, o = houses.home(), houses.orders()[0]
    with pytest.raises(Refused):
        houses.keeper.done(home, o["id"], None, "")    # nobody approved it
    houses.keeper.approve(home, o["id"])
    with pytest.raises(Refused):
        houses.keeper.approve(home, o["id"])
    with pytest.raises(ValueError):
        houses.keeper.done(home, o["id"], "ghosts", "")
    houses.keeper.done(home, o["id"], "broken", "Replaced it.")
    houses.look()
    assert houses.orders()[0]["result"] is None and houses.keeper.page()["record"]["finished"] == 0
    later(monkeypatch, CHECK_AFTER_S + 1)
    houses.look()
    first = houses.orders()[-1]
    assert first["result"] == "still_there" and [x["by_"] for x in first["log"]] == ["app", "staff", "staff", "app"]
    again = houses.orders()[0]                         # and it looks again, now knowing what did not help
    assert again["state"] == "proposed" and {"did_not_help", "comes_back"} <= signs(again)
    assert again["found"]["causes"][0]["cause"] != "broken"


def test_a_repair_that_worked_is_remembered_for_the_next_fault_in_another_home(houses, monkeypatch):
    houses.live(300)
    houses.skip.add(("flat-101", "living.rh"))
    houses.live(60)
    houses.look()
    o = houses.orders()[0]
    houses.keeper.approve(houses.home(), o["id"])
    houses.keeper.done(houses.home(), o["id"], "wrong_setup", "")
    houses.skip.clear()
    houses.live(30)
    later(monkeypatch, CHECK_AFTER_S + 1)
    houses.look()
    assert houses.orders()[0]["result"] == "fixed"
    record = houses.keeper.page()["record"]
    assert (record["finished"], record["fixed"]) == (1, 1)
    houses.skip.add(("flat-102", next(c.channel_id for c in houses.stores["flat-102"].inv.channels if c.measurand == "relative_humidity")))
    houses.live(60)
    houses.look()
    assert any("was the cause 1 times" in f["text"] for f in houses.orders("flat-102")[0]["found"]["findings"])


def test_equipment_that_was_switched_off_is_not_called_repaired(houses, monkeypatch):
    houses.live(20 * 60, **{"flat-101/living.temp": lambda n: 28 + 0.1 * (n % 3)})
    running(houses, 20)
    houses.look()
    o = next(o for o in houses.orders() if o["kind"] == "equipment_no_help")
    houses.keeper.approve(houses.home(), o["id"])
    houses.keeper.done(houses.home(), o["id"], "no_effect", "")
    houses.home().service.set_climate("living", None)
    later(monkeypatch, CHECK_AFTER_S + 1)
    houses.look()
    assert houses.orders()[0]["result"] is None


def test_nobody_is_sent_into_a_home_where_gas_is_suspected(houses, monkeypatch):
    houses.skip.add(("flat-101", "living.rh"))
    houses.live(60)
    houses.look()
    monkeypatch.setattr(type(houses.home().service), "gas_alert", lambda self: True)
    with pytest.raises(Refused, match="Gas"):
        houses.keeper.approve(houses.home(), houses.orders()[0]["id"])
    assert houses.orders()[0]["state"] == "proposed"


def test_the_app_alone_never_sets_or_switches_anything(houses):
    houses.live(20 * 60, **{"flat-101/living.temp": lambda n: 28 + 0.1 * (n % 3), "flat-101/living.rh": None})
    running(houses, 20)
    tables = ("setpoints", "switch_wishes", "permissions", "auto_mode", "messages", "notices", "alert_acks")
    count = lambda: [houses.stores["flat-101"].store.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables]  # noqa: E731
    before = count()
    houses.look(4)
    assert houses.orders() and count() == before and all(o["state"] == "proposed" for o in houses.orders())


def test_no_lead_means_that_it_says_it_cannot_tell(policy):
    plan = policy.causes.faults["equipment_no_help"]
    assert rank(plan, [], {}, policy.causes.findings).verdict == "open"
    one = [Finding(by="equipment", sign="flat", text="")]
    assert rank(plan, one, {}, policy.causes.findings).verdict == "likely"
    both = [*one, Finding(by="sensor", sign="sensor_flagged", text="")]
    assert rank(plan, both, {}, policy.causes.findings).causes[0].cause == "sensor_wrong"


def test_only_staff_see_and_decide_the_work(houses, policy):
    houses.skip.add(("flat-101", "living.rh"))
    houses.live(60)
    app = create_app(houses.building, policy, [], passcode=CODE)
    app.state.caretaker.look()
    app.state.caretaker.look()
    c = TestClient(app)
    order = houses.orders()[0]["id"]
    tries = [("get", "/api/building/work"), ("get", "/api/building/model.ttl"), ("post", f"/api/work/{order}/approve?home=flat-101")]
    assert all(getattr(c, m)(p).status_code == 401 for m, p in tries)
    c.post("/api/session", json={"passcode": CODE})
    assert [getattr(c, m)(p).status_code for m, p in tries] == [200, 200, 200]
    assert c.post(f"/api/work/{order}/approve?home=flat-101").status_code == 409
    assert c.post("/api/work/999/approve?home=flat-101").status_code == 404
    assert c.post(f"/api/work/{order}/done?home=flat-101", json={"cause": "loose_wire"}).status_code == 200


def test_the_building_model_uses_only_classes_that_brick_has(houses):
    text = brick(houses.building)
    assert set(re.findall(r" a brick:([\w.]+)", text)) <= BRICK and {*POINT.values(), *UNIT.values()} <= BRICK
    things, used = set(re.findall(r"^:(\S+) a ", text, re.M)), set(re.findall(r"brick:\w+ :(\S+)", text))
    assert used <= things                              # nothing points to something that is not there
    assert sum(len(s.inv.channels) for s in houses.stores.values()) == text.count("brick:isPointOf")


def test_every_plan_can_be_reached_and_has_words(policy):
    said = {s for p in policy.causes.faults.values() for c in p.causes.values() for s in c.signs}
    source = "".join((CONFIG.parent / "src/copilot/api" / n).read_text(encoding="utf-8") for n in ("investigate.py", "../quality/air_unit.py", "wear.py", "engineer.py"))
    assert all(f'"{s}"' in source for s in said)       # a sign that no specialist reports would never count
    assert Investigation.model_validate({"verdict": "open", "findings": [], "causes": [], "asked": []})
    assert timedelta(hours=policy.causes.due_h[1]) < timedelta(hours=policy.causes.due_h[2])
