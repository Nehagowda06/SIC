"""Electricity: the forecast, what never goes off, and that a home's own numbers stay in that home."""

import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from conftest import CONFIG, FakeClock, History
from fastapi.testclient import TestClient
from test_engineer import CODE

from copilot.api import engineer, meters
from copilot.api.app import create_app, create_building
from copilot.api.twin import brick
from copilot.api.work import CHECK_AFTER_S, Caretaker
from copilot.contracts import BuildingConfig, DeviceConfig, Investigation, Origin
from copilot.evidence.router import measurable
from copilot.policy import load_building, load_inventory
from copilot.quality import energy
from copilot.sensors import registry
from copilot.sensors.drivers import meter_replay
from copilot.store import home_db, utc_now

DAY = [0.2] * 7 + [0.6, 0.5] + [0.3] * 8 + [0.9, 1.1, 1.0, 0.8, 0.6, 0.4, 0.2]


class MovingClock(FakeClock):
    """Wall clock and monotonic clock go together."""

    def __init__(self, now: datetime):
        super().__init__(start_s=400 * 86400)
        self.zero = now.timestamp() - self.now_s

    def utc(self) -> str:
        return datetime.fromtimestamp(self.zero + self.now_s, timezone.utc).isoformat(timespec="milliseconds")


# ------------------------------------------------------------------ the forecast

def test_the_forecast_follows_the_habits_of_the_meter():
    f = energy.forecast(DAY * 28, start=0)
    assert f.total == pytest.approx(sum(DAY), rel=0.15) and f.low < f.total < f.high
    assert max(range(24), key=f.hours.__getitem__) in (17, 18, 19) and min(f.hours) >= 0
    later = energy.forecast((DAY * 29)[6:6 + 672], start=6)
    assert later.hours[0] < later.hours[12]                               # it knows at which hour it begins


def test_it_says_nothing_before_it_knows_fourteen_days():
    assert energy.forecast(DAY * 13, start=0) is None
    assert energy.forecast(DAY * 14, start=0) is not None
    assert energy.forecast([None] * 672, start=0) is None and energy.forecast([0.0] * 672, start=0) is None


def test_gaps_do_not_break_it():
    past = [None if n % 5 == 0 else v for n, v in enumerate(DAY * 28)]
    assert np.isfinite(energy.forecast(past, start=0).hours).all()


# ------------------------------------------------------------------ something stays on

def test_a_load_that_stays_on_is_found_after_three_days_and_kept_until_it_ends():
    quiet = [0.20, 0.21, 0.19] * 9
    assert energy.stays_on(quiet) is None and energy.still_on(quiet + [0.31] * 2) is None
    x = energy.still_on(quiet + [0.31] * 3)
    assert x.days == 3 and x.extra_kw == pytest.approx(0.11, abs=0.02)
    late = energy.still_on(quiet + [0.31] * 30)
    assert energy.stays_on(quiet + [0.31] * 30) is None and late.days == 30        # by then the rule alone calls it usual
    assert energy.still_on(quiet + [0.31] * 30 + [0.2]) is None
    assert energy.still_on(quiet + [0.31] * 5 + [float("nan")] + [0.31]).days == 7


def test_a_small_change_or_a_day_with_a_gap_is_no_waste():
    quiet = [0.20, 0.21, 0.19] * 9
    assert energy.still_on(quiet + [0.23] * 5) is None
    assert energy.still_on(quiet + [0.4, float("nan"), 0.4]) is None
    assert np.isnan(energy.always_on([0.1] * 23 + [float("nan")])) and energy.always_on([0.1] * 3 + [5.0] * 21) == pytest.approx(0.1)


# ------------------------------------------------------------------ the recording

def test_the_recording_plays_the_same_hour_of_the_week(tmp_path):
    file = tmp_path / "m.csv"
    file.write_text("hour,kwh\n" + "".join(f"{i},{i // 168 + (i % 168) / 1000}\n" for i in range(336)), encoding="utf-8")
    now = datetime(2026, 12, 30, 15, 30)                                   # a Wednesday, hour 63 of the week
    a, b = (meter_replay.counter(str(file), now.replace(minute=0) + timedelta(hours=n)) for n in (0, 1))
    assert b - a == pytest.approx(1.063) and meter_replay.recorded_use(str(file), datetime(2026, 12, 30, 15), now) == 1.063
    assert meter_replay.recorded_use(str(file), datetime(2026, 12, 23, 15), now) == 0.063
    assert meter_replay.recorded_use(str(file), datetime(2026, 12, 16, 15), now) is None
    config = DeviceConfig.model_validate({"device_id": "m", "model": "Recording", "driver": "meter_replay", "zone_id": "z", "interval_s": 10, "options": {"path": str(file)},
                                          "channels": [{"channel_id": "k", "measurand": "electricity_used", "unit": "kWh", "range": [0, 1e7], "resolution": 0.001, "calibration": "factory", "may_claim": ["electricity_used"]}]})
    driver = registry.create(config)
    driver.open()
    first, second = driver.read()[0].value, driver.read()[0].value
    assert driver.origin is Origin.REPLAY and second >= first > 0


# ------------------------------------------------------------------ in the app

class Metered:
    """Flat 102 and the building of the example, whose meters are written by hand here, as if they were live."""

    def __init__(self, policy, folder, now, live=True):
        config = BuildingConfig.model_validate({"name": "Test", "homes": {
            "flat-102": {"label": "Flat 102", "inventory": "inventory.energy-studio.yaml"},
            "main-meter": {"label": "Main meter", "inventory": "inventory.energy-building.yaml"}}})
        self.clock, self.stores, self.origin = MovingClock(now), {}, Origin.LIVE if live else Origin.REPLAY
        for h, x in config.homes.items():
            self.stores[h] = History(home_db(h, folder), load_inventory(CONFIG / x.inventory, policy.lexicon), self.clock)
        self.building = create_building(config, policy, [], folder, self.clock)
        self.keeper, self.total = Caretaker(self.building), {"flat-102": 1000.0, "main-meter": 5000.0}

    def hours(self, uses, skip=()):
        """uses: home -> kWh in each hour. The counter is read once at each full hour."""
        for n in range(len(next(iter(uses.values())))):
            for h, use in uses.items():
                self.total[h] += use[n]
            self.clock.now_s += 3600
            self.read(skip)

    def read(self, skip=()):
        for h, store in self.stores.items():
            store.beat()
            if h not in skip:
                store.add("studio.kwh" if h == "flat-102" else "main.kwh", self.total[h], origin=self.origin)
        for h in self.building.homes.values():
            meters.keep(h.service)

    def service(self, home):
        return self.building.homes[home].service

    def close(self):
        for s in self.stores.values():
            s.store.close()
        self.building.close()


@pytest.fixture
def metered(policy, tmp_path):
    m = Metered(policy, tmp_path, datetime(2026, 11, 2).astimezone())
    m.read()
    yield m
    m.close()


def days(n, extra=0.0, times=1):
    return [round(times * v + extra, 3) for v in DAY * n]


def test_hours_come_from_the_counter_and_a_silent_hour_stays_unknown(metered):
    metered.hours({"flat-102": DAY[:5], "main-meter": days(1, times=20)[:5]})
    metered.hours({"flat-102": DAY[5:7], "main-meter": days(1)[5:7]}, skip=("flat-102",))
    metered.hours({"flat-102": DAY[7:10], "main-meter": days(1)[7:10]})
    (own,) = meters.overview(metered.service("flat-102"), staff=False)
    # Hours 5 and 6 have no reading at one end or at both, and nor has 7, which begins without one.
    assert own["last_24"][-10:] == [*DAY[:5], None, None, None, *DAY[8:10]] and own["today_hours"] == 7
    assert own["today_kwh"] == round(sum(DAY[:5]) + sum(DAY[8:10]), 1) and own["forecast"] is None and own["extra"] is None


def test_a_counter_that_was_changed_or_jumped_gives_no_use(metered):
    metered.total["flat-102"] = 3.0                                         # a new meter starts low
    metered.hours({"flat-102": [0.2, 0.2], "main-meter": [1, 1]})
    metered.total["flat-102"] += 500                                       # no home uses 500 kWh in an hour
    metered.hours({"flat-102": [0.2, 0.2], "main-meter": [1, 1]})
    (own,) = meters.overview(metered.service("flat-102"), staff=False)
    assert own["last_24"][-4:] == [None, 0.2, None, 0.2]


def test_after_some_weeks_there_is_a_forecast_and_a_load_that_stays_on_is_seen(metered):
    metered.hours({"flat-102": days(24), "main-meter": days(24, times=20)})
    (own,) = meters.overview(metered.service("flat-102"), staff=False)
    assert own["forecast"]["low"] < sum(DAY) < own["forecast"]["high"] and len(own["forecast"]["hours"]) == 24 and own["extra"] is None
    metered.hours({"flat-102": days(4, extra=0.12), "main-meter": days(4, times=20)})
    (own,) = meters.overview(metered.service("flat-102"), staff=False)
    assert own["extra"] == {"extra_w": 120, "usual_w": 200, "days": 4, "kwh_a_day": 2.9}


def test_the_numbers_of_a_home_never_reach_staff_and_a_new_tenant_gets_none_of_the_old(metered, policy):
    metered.hours({"flat-102": days(28, extra=0.0), "main-meter": days(28, times=20)})
    metered.hours({"flat-102": days(4, extra=0.12), "main-meter": days(4, times=20)})
    web = TestClient(create_app(metered.building, policy, [], passcode=CODE))
    assert web.get("/api/building/electricity").status_code == 401
    web.post("/api/session", json={"passcode": CODE})
    flat, main = web.get("/api/building/electricity").json()
    (own,), (shared,) = flat["meters"], main["meters"]
    assert set(own) == {"id", "label", "shared", "origin", "answers", "private", "recording"} and own["answers"] and shared["forecast"]
    counter = f"{metered.total['flat-102']:.0f}"
    for page in ("/api/state", "/api/sensors", "/api/series?channel_id=studio.kwh&window_s=600", "/api/inventory", "/api/overview", "/api/alerts"):
        assert counter not in web.get(page + ("&" if "?" in page else "?") + "home=flat-102").text, page
    for page in ("/api/building/sensors", "/api/building/faults", "/api/building/work", "/api/building", "/api/building/equipment"):
        assert counter not in web.get(page).text, page
    assert web.get("/api/home/electricity").status_code in (401, 403)                # staff are not a screen of the home
    assert meters.KIND not in {f["kind"] for f in engineer.faults(metered.building.homes["flat-102"])}

    service = metered.service("flat-102")
    with service.open() as s:
        s.start_tenancy()
        with s.transaction():
            s.db.execute("UPDATE tenancies SET ts_utc = ?", (metered.clock.utc(),))
    meters.keep(service)
    (own,) = meters.overview(service, staff=False)
    assert own["today_kwh"] is None and own["last_24"] == [None] * 24 and own["extra"] is None
    with service.open() as s:
        assert s.db.execute("SELECT COUNT(*) FROM meter_hours").fetchone()[0] == 0


def test_the_screen_of_the_home_gets_its_numbers_and_no_hint_to_switch_while_gas_is_suspected(metered, policy):
    metered.hours({"flat-102": days(28), "main-meter": days(28)})
    metered.hours({"flat-102": days(4, extra=0.12), "main-meter": days(4)})
    app = create_app(metered.building, policy, [], passcode=CODE)
    staff, screen = TestClient(app), TestClient(app)
    assert screen.get("/api/home/electricity").status_code == 401
    staff.post("/api/session", json={"passcode": CODE})
    code = staff.post("/api/pairing?home=flat-102").json()["code"]
    assert screen.post("/api/pair", json={"code": code, "label": "Tablet"}).status_code == 200
    (m,) = screen.get("/api/home/electricity").json()["meters"]
    assert m["extra"]["extra_w"] == 120 and m["forecast"]
    home = screen.get("/api/home").json()
    assert home["electricity"] is True and "electricity_used" not in json.dumps(home)
    screen.post("/api/home/ask", json={"question": "I smell gas"})
    (m,) = screen.get("/api/home/electricity").json()["meters"]
    assert m["extra"] is None and m["forecast"]


def shared_waste(metered):
    metered.hours({"flat-102": days(28), "main-meter": days(28, times=20)})
    metered.hours({"flat-102": days(4), "main-meter": days(4, extra=2.5, times=20)})
    metered.keeper.look()
    metered.keeper.look()
    return metered.keeper.page()["homes"][1]["orders"]


def test_waste_in_the_building_becomes_a_work_order_that_does_not_claim_to_know_the_cause(metered):
    (o,) = shared_waste(metered)
    found = Investigation.model_validate(o["found"])
    assert o["kind"] == meters.KIND and o["state"] == "proposed" and {f.sign for f in found.findings} >= {"power_at_once", "power_only"}
    assert found.verdict == "open" and [c.cause for c in found.causes[:2]] == ["left_on", "something_new"]
    (f,) = [f for f in engineer.faults(metered.building.homes["main-meter"]) if f["kind"] == meters.KIND]
    assert "2500 W" in f["detail"] and f["since_s"] == 4 * 86400


def test_a_repair_is_judged_only_after_a_whole_day_of_the_calendar(metered):
    (o,) = shared_waste(metered)
    home = metered.building.homes["main-meter"]
    metered.keeper.approve(home, o["id"])
    metered.keeper.done(home, o["id"], "left_on", "")
    db = metered.stores["main-meter"].store

    def look():
        # The order was marked as done one hour ago by the clock of this test, and long enough ago for the general wait.
        with db.transaction():
            db.db.execute("UPDATE work_orders SET updated_utc = ? WHERE result IS NULL", (done_at,))
        metered.keeper.look()
        return metered.keeper.page()["homes"][1]["orders"][0]["result"]

    done_at = metered.clock.utc()
    assert done_at < utc_now() and CHECK_AFTER_S < 86400
    metered.hours({"flat-102": DAY[:20], "main-meter": days(1, times=20)[:20]})
    assert look() is None
    metered.hours({"flat-102": DAY[20:] + DAY[:2], "main-meter": days(1, times=20)[20:] + days(1, times=20)[:2]})
    assert look() == "fixed"


def test_meters_are_in_the_building_model(metered):
    text = brick(metered.building)
    assert "a brick:Building_Electrical_Meter" in text and "a brick:Electrical_Energy_Usage_Sensor" in text


def test_the_counter_leads_to_no_answer(policy):
    inv = load_inventory(CONFIG / "inventory.energy-studio.yaml", policy.lexicon)
    q = policy.lexicon.quantities["electricity_used"]
    assert "electricity_used" not in measurable(inv, policy.lexicon, list(inv.zones)) and not (q.unavailable_reason or q.terms or q.hints)


@pytest.mark.parametrize("change", [{"channel_id": "studio.temp"}, {"channel_id": "nothing"}, None])
def test_a_wrong_meter_is_refused_at_once(policy, change):
    raw = load_inventory(CONFIG / "inventory.energy-studio.yaml", policy.lexicon).model_dump(mode="json")
    raw["meters"] = [] if change is None else [{**raw["meters"][0], **change}]
    with pytest.raises(ValueError):
        type(load_inventory(CONFIG / "inventory.energy-studio.yaml", policy.lexicon)).model_validate(raw)


def test_the_example_shows_what_it_says(policy, tmp_path, monkeypatch):
    """Ten weeks of a recording: the past is there from the first minute, on any day of the week."""
    monkeypatch.setenv("COPILOT_HOMES_FILE", "homes.energy.yaml")
    assert set(load_building(CONFIG).homes) == {"flat-101", "flat-102", "main-meter"}
    monkeypatch.chdir(CONFIG.parent)
    for n, now in enumerate((datetime(2026, 12, 28, 0, 5), datetime(2027, 1, 3, 23, 50))):          # Monday night and Sunday night
        folder = tmp_path / str(n)
        folder.mkdir()
        m = Metered(policy, folder, now.astimezone(), live=False)
        m.read()
        (own,), (shared,) = (meters.overview(m.service(h), staff=False) for h in ("flat-102", "main-meter"))
        assert own["origin"] == "replay" and own["forecast"] and own["known_days"] >= 55
        assert 60 <= own["extra"]["extra_w"] <= 140 and own["extra"]["days"] >= 7
        assert 800 <= shared["extra"]["extra_w"] <= 1200 and shared["forecast"]["kwh"] > 200
        m.close()


def test_what_the_documents_say_was_measured():
    r = json.loads((CONFIG.parent / "results/energy.json").read_text(encoding="utf-8"))
    assert r["rules_frozen_in_commit"] and r["forecast_home"]["better_than"]["same_as_last_week"] >= 0.2 and r["waste"]["app"]["found"]["100 W"] >= 0.8
