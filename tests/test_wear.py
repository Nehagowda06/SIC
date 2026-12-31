"""Equipment that gets weaker: what counts as a good start, when it warns, when it keeps quiet, and what a repair must show."""

from datetime import datetime, timedelta, timezone

import pytest
from conftest import CONFIG, History
from fastapi.testclient import TestClient
from test_energy import MovingClock
from test_engineer import CODE

from copilot.api import engineer, wear
from copilot.api.app import create_app, create_building
from copilot.api.work import Caretaker
from copilot.contracts import BuildingConfig, Investigation, Origin, WearRule
from copilot.policy import load_building, load_inventory
from copilot.quality.wear import Start, judge, measure
from copilot.store import home_db

RULE = WearRule()


def starts(*moved, first=0):
    return [Start(first + n, 28.0, m) for n, m in enumerate(moved)]


USUAL = [4.0, 4.2, 3.8, 4.1, 3.9] * 8


def test_it_learns_first_and_then_sees_a_loss_but_not_one_bad_day():
    w = judge(starts(*USUAL[:39]), 39, RULE)
    assert (w.state, w.learned) == ("learning", 39)
    assert judge(starts(*USUAL), 40, RULE).state == "quiet"                      # nothing to compare with yet
    assert judge(starts(*USUAL, *[4.0] * 6), 46, RULE).state == "same"
    assert judge(starts(*USUAL, *[4.0] * 5, 0.5), 46, RULE).state == "same"
    w = judge(starts(*USUAL, *[2.8] * 6), 46, RULE)
    assert w.state == "weaker" and w.lost == pytest.approx(0.3) and w.usual_c == pytest.approx(4.0)


def test_a_slow_loss_is_not_learned_as_usual():
    slow = [4 * (1 - n / 200) for n in range(100)]
    assert judge(starts(*USUAL, *slow), 140, RULE).state == "weaker"


def test_it_does_not_judge_a_room_that_follows_other_things_or_old_news():
    assert judge(starts(*[0.2, 5.0] * 23), 46, RULE).state == "unfit"
    assert judge(starts(*[0.3] * 46), 46, RULE).state == "unfit"
    assert judge(starts(*USUAL, *[2.0] * 6), 46 + RULE.recent_days, RULE).state == "quiet"
    one_day = [Start(0, 28, 4.0)] * 45
    assert judge(one_day, 0, RULE).state == "learning"                           # one day is not enough, however busy


def test_after_a_repair_only_newer_starts_count_and_usual_is_learned_again():
    broken = starts(*USUAL, *[2.0] * 6)
    assert judge(broken, 46, RULE, recent_from=45).state == "quiet"
    assert judge([*broken, *starts(*[4.0] * 6, first=46)], 52, RULE, recent_from=45).state == "same"
    stronger = [*broken, *starts(*[6.0] * 46, first=46)]
    assert judge(stronger, 92, RULE, reset=45).usual_c == 6.0
    assert judge(stronger[:60], 60, RULE, reset=45).usual_c == pytest.approx(4.0)     # not enough new ones yet


def test_the_right_way_depends_on_what_it_does():
    assert measure([28, 28.2, 28.1], [25, 25.2]) == pytest.approx((28.1, 3.0))
    assert measure([18, 18], [20, 21], heating=True) == (18, 2.5)
    assert measure([], [25]) is None


# ------------------------------------------------------------------ in the app

class Cooled:
    """Two flats of the simulation, whose air conditioners are written by hand here. No recording is used."""

    def __init__(self, policy, folder):
        config = BuildingConfig.model_validate({"name": "Test", "homes": {
            "flat-101": {"label": "Flat 101", "inventory": "inventory.sim-studio.yaml"},
            "flat-102": {"label": "Flat 102", "inventory": "inventory.sim-studio.yaml"}}})
        self.clock = MovingClock(datetime.now(timezone.utc) - timedelta(days=70))
        self.stores = {h: History(home_db(h, folder), load_inventory(CONFIG / x.inventory, policy.lexicon), self.clock) for h, x in config.homes.items()}
        self.building = create_building(config, policy, [], folder, self.clock)
        self.session, self.keeper = "s1", Caretaker(self.building)

    def log(self, home, doing, temp):
        self.stores[home].store.log_climate(control_id="studio-ac", zone_id="studio", doing=doing, target_c=22.0, temp_c=temp, reason=None,
                                            session_id=self.session, ts_utc=self.clock.utc())

    def run(self, moved, rest_min=70, run_min=35, start=28.0):
        """One day: a rest, then a run in which each flat gets colder by its own amount in the first half hour."""
        self.clock.now_s += 86400 - 60 * (rest_min + run_min)
        for h in moved:
            self.log(h, "idle", start)
        for minute in range(rest_min + run_min + 1):
            for h, m in moved.items():
                if minute == rest_min:
                    self.log(h, "cooling", start)
                self.stores[h].add("studio.temp", round(start - m * max(0, minute - rest_min) / 28, 2))
            self.clock.now_s += 60
        for h in moved:
            self.log(h, "idle", start)
            self.stores[h].beat()
            wear.keep(self.service(h))

    def service(self, home):
        return self.building.homes[home].service

    def stored(self, home):
        with self.service(home).open() as s:
            return s.equipment_starts("studio-ac")

    def faults(self, home):
        return [f for f in engineer.faults(self.building.homes[home]) if f["kind"] == wear.KIND]

    def close(self):
        for s in self.stores.values():
            s.store.close()
        self.building.close()


@pytest.fixture
def cooled(policy, tmp_path):
    c = Cooled(policy, tmp_path)
    yield c
    c.close()


def test_only_a_run_after_an_hour_of_rest_that_lasts_half_an_hour_counts(cooled):
    cooled.run({"flat-101": 4.0})
    (row,) = cooled.stored("flat-101")
    assert row["moved_c"] == pytest.approx(4.0, abs=0.3) and row["start_c"] == 28.0 and row["origin"] == "sim" and row["doing"] == "cooling"
    assert row["day"] == datetime.fromisoformat(cooled.clock.utc()).astimezone().date().isoformat()          # the date, and no time
    cooled.run({"flat-101": 4.0}, run_min=20)
    assert len(cooled.stored("flat-101")) == 1
    cooled.log("flat-101", "cooling", 28.0)                # it had only just stopped
    cooled.clock.now_s += 60
    cooled.run({"flat-101": 4.0}, rest_min=20)
    assert len(cooled.stored("flat-101")) == 1


def test_nothing_is_concluded_over_a_restart_or_a_time_when_it_was_held(cooled):
    now = datetime.now(timezone.utc)
    at = lambda m, doing, session="a", n=[0]: {"id": n.__setitem__(0, n[0] + 1) or n[0], "doing": doing, "session_id": session,  # noqa: E731, B006
                                              "ts_utc": (now - timedelta(minutes=m)).isoformat()}
    good = lambda *log: len(wear._good_runs(list(log), now, RULE))  # noqa: E731
    assert good(at(200, "idle"), at(100, "cooling"), at(50, "idle")) == 1
    assert good(at(200, "idle"), at(100, "cooling")) == 1                                    # it still runs
    assert good(at(200, "held"), at(100, "cooling"), at(50, "idle")) == 0
    assert good(at(200, "idle"), at(100, "cooling", "b"), at(50, "idle", "b")) == 0
    assert good(at(200, "idle"), at(100, "cooling"), at(10, "idle", "b")) == 0
    assert good(at(200, "off"), at(100, "cooling"), at(90, "cooling"), at(50, "idle")) == 1   # only the target was changed


def test_a_unit_that_gets_weaker_becomes_a_work_order_and_a_repair_counts_only_after_new_starts(cooled, policy):
    for _ in range(42):
        cooled.run({"flat-101": 4.0, "flat-102": 4.0})
    assert not cooled.faults("flat-101")
    for n in range(12):
        cooled.run({"flat-101": 4.0 * (1 - 0.04 * n), "flat-102": 4.0})
    (fault,) = cooled.faults("flat-101")
    assert not cooled.faults("flat-102") and fault["level"] == 3 and "less than usual" in fault["detail"]
    cooled.keeper.look()
    cooled.keeper.look()
    web = TestClient(create_app(cooled.building, policy, [], passcode=CODE))
    web.post("/api/session", json={"passcode": CODE})
    order = next(o for o in web.get("/api/building/work").json()["homes"][0]["orders"] if o["kind"] == wear.KIND)
    found = Investigation.model_validate(order["found"])
    assert {"weaker_slowly", "others_strong"} <= {f.sign for f in found.findings} and found.causes[0].cause == "dirty"
    assert found.verdict == "possible"                      # a thermometer cannot tell a filter from the refrigerant
    page = web.get("/api/building/equipment").json()
    (ac,) = [q["strength"] for q in page[0]["equipment"] if q["id"] == "studio-ac"]
    assert ac["states"][0]["state"] == "weaker" and ac["months"] and ac["note"] is None

    # The order is decided at the time of the computer, and the clock of this test has not reached it yet.
    cooled.clock.zero = datetime.now(timezone.utc).timestamp() - cooled.clock.now_s
    assert web.post(f"/api/work/{order['id']}/approve?home=flat-101").status_code == 200
    assert web.post(f"/api/work/{order['id']}/done?home=flat-101", json={"cause": "dirty", "note": ""}).status_code == 200
    inv = cooled.stores["flat-101"].inv
    for n in range(7):
        with cooled.service("flat-101").open() as s:
            assert wear.watched_long_enough(cooled.service("flat-101"), s, inv, "studio-ac") == (n >= 6)
        assert not cooled.faults("flat-101")
        cooled.run({"flat-101": 4.0, "flat-102": 4.0})


def test_when_all_rooms_got_weaker_the_weather_comes_first(cooled):
    for _ in range(42):
        cooled.run({"flat-101": 4.0, "flat-102": 4.0})
    for n in range(12):
        cooled.run({"flat-101": 4.0 * (1 - 0.04 * n), "flat-102": 4.0 * (1 - 0.04 * n)})
    cooled.keeper.look()
    cooled.keeper.look()
    with cooled.service("flat-101").open() as s:
        order = next(o for o in s.work_orders() if o["kind"] == wear.KIND)
    assert order["found"]["causes"][0]["cause"] == "weather"


def test_a_declined_order_does_not_come_back_at_the_next_look(cooled):
    for m in [4.0] * 42 + [2.4] * 8:
        cooled.run({"flat-101": m, "flat-102": 4.0})
    home = cooled.building.homes["flat-101"]

    def orders():
        with cooled.service("flat-101").open() as s:
            return [o for o in s.work_orders() if o["kind"] == wear.KIND]

    cooled.keeper.look()
    cooled.keeper.look()
    cooled.keeper.decline(home, orders()[0]["id"], "The room is a store now.")
    for _ in range(3):
        cooled.keeper.look()
    assert len(orders()) == 1 and cooled.faults("flat-101")          # the page Faults still shows it


def test_a_coarse_thermometer_is_not_trusted_with_a_small_change(cooled):
    inv = cooled.stores["flat-101"].inv.model_copy(deep=True)
    for _ in range(47):
        cooled.run({"flat-101": 3.0})
    service, control = cooled.service("flat-101"), inv.controls[0]
    with service.open() as s:
        assert wear.condition(service, s, inv, control)["cooling"].state == "same"
        inv.channel(control.channel_id).resolution = 1.0             # a DHT11: a quarter of 3 degrees is less than one step
        assert wear.condition(service, s, inv, control)["cooling"].state == "unfit"


def test_the_example_shows_a_recording_and_says_so(policy, tmp_path, monkeypatch):
    monkeypatch.chdir(CONFIG.parent)
    monkeypatch.setenv("COPILOT_HOMES_FILE", "homes.wear.yaml")
    config = load_building(CONFIG)
    clock = MovingClock(datetime.now(timezone.utc))
    stores = {h: History(home_db(h, tmp_path), load_inventory(CONFIG / x.inventory, policy.lexicon), clock) for h, x in config.homes.items()}
    building = create_building(config, policy, [], tmp_path, clock)
    service = building.homes["flat-102"].service
    wear.keep(service)
    wear.keep(service)
    with service.open() as s:
        rows = s.equipment_starts("studio-ac")
        assert len(rows) == 448 and {r["origin"] for r in rows} == {Origin.REPLAY.value}
        s.start_tenancy()
        assert len(s.equipment_starts("studio-ac")) == 448           # it is about the equipment, not about who lives there
    ac = next(q for q in engineer.equipment(service) if q["id"] == "studio-ac")["strength"]
    assert ac["states"][0]["state"] == "weaker" and "added by us" in ac["note"]
    (fault,) = [f for f in engineer.faults(building.homes["flat-102"]) if f["kind"] == wear.KIND]
    assert "recording" in fault["detail"]
    keeper = Caretaker(building)
    keeper.look()
    keeper.look()
    with service.open() as s:
        (order,) = [o for o in s.work_orders() if o["kind"] == wear.KIND]
    assert "strength_recorded" in {f["sign"] for f in order["found"]["findings"]}
    for x in stores.values():
        x.store.close()
    building.close()
