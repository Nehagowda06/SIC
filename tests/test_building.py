"""Several homes behind one dashboard: each screen sees one home, and nothing crosses over."""

import json

import pytest
from conftest import CONFIG, History
from fastapi.testclient import TestClient

from copilot.api.app import create_app, create_building
from copilot.api.archive import Unavailable
from copilot.api.building import CODE_S
from copilot.contracts import BuildingConfig, Origin
from copilot.llm import ScriptedProvider
from copilot.policy import load_building, load_demo, load_inventory, load_scenarios
from copilot.relay import newest
from copilot.sensors.drivers.remote import Driver as Remote, remote_copy
from copilot.store import ApiStore, home_db

CODE = "test-passcode"
FLAT = ["Living room", "Bedroom", "Kitchen", "Bathroom"]
STUDIO = ["Studio", "Kitchen", "Bathroom"]


@pytest.fixture
def homes(policy, clock, tmp_path):
    """Two homes with different temperatures, and the databases their edge processes would write."""
    config = BuildingConfig(name="Test house", homes={
        k: v for k, v in load_building(CONFIG).homes.items() if k in ("flat-101", "flat-102")})
    stores = {}
    for (home_id, h), temp in zip(config.homes.items(), (25.0, 19.0)):
        inv = load_inventory(CONFIG / h.inventory, policy.lexicon)
        stores[home_id] = History(home_db(home_id, tmp_path), inv, clock)
        for c in inv.channels:
            stores[home_id].add(c.channel_id, {"air_temperature": temp, "relative_humidity": 50.0}.get(c.measurand, 1.0),
                                flags=["UNCALIBRATED"] if c.hazard else ())
    yield config, stores
    for s in stores.values():
        s.store.close()


@pytest.fixture
def app(homes, policy, clock, tmp_path):
    return create_app(create_building(homes[0], policy, [], tmp_path, clock), policy, [], load_scenarios(CONFIG), clock, CODE)


@pytest.fixture
def staff(app):
    c = TestClient(app)
    assert c.post("/api/session", json={"passcode": CODE}).status_code == 200
    return c


@pytest.fixture
def screen(app, staff):
    def connect(home_id, label="Hall"):
        code = staff.post(f"/api/pairing?home={home_id}").json()["code"]
        c = TestClient(app)
        assert c.post("/api/pair", json={"code": code, "label": label}).status_code == 200
        return c
    return connect


# --------------------------------------------------------------- which screen, which home

@pytest.mark.parametrize("path", ["/api/home", "/api/health", "/api/home/history", "/api/home/messages", "/api/profile"])
def test_a_screen_that_was_never_connected_sees_nothing(app, path):
    c = TestClient(app)
    assert c.get(path).status_code == 401
    c.cookies.set("copilot_monitor", "flat-101.guess", path="/api")
    assert c.get(path).status_code == 401
    assert c.get("/api/session").json()["home"] is None


def test_each_screen_shows_its_own_home_whatever_it_asks_for(screen):
    a, b = screen("flat-101"), screen("flat-102")
    assert a.get("/api/session").json()["home"] == "Flat 101"
    rooms = lambda c: [r["label"] for r in c.get("/api/home?home=flat-102").json()["rooms"]]  # noqa: E731
    assert rooms(a) == FLAT and rooms(b) == STUDIO


def test_a_code_works_once_and_only_for_a_while(app, staff, clock):
    code = staff.post("/api/pairing?home=flat-101").json()["code"]
    c = TestClient(app)
    assert c.post("/api/pair", json={"code": code}).status_code == 200
    assert TestClient(app).post("/api/pair", json={"code": code}).status_code == 401
    now = [0.0]
    app.state.building._now = lambda: now[0]
    late = staff.post("/api/pairing?home=flat-101").json()["code"]
    now[0] = CODE_S + 1
    assert TestClient(app).post("/api/pair", json={"code": late}).status_code == 401


def test_codes_cannot_be_guessed_quickly(app, staff):
    code = staff.post("/api/pairing?home=flat-101").json()["code"]
    c = TestClient(app)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert c.post("/api/pair", json={"code": wrong}).status_code == 401
    assert c.post("/api/pair", json={"code": code}).status_code == 429


def test_a_new_code_replaces_the_old_one(staff, app):
    old = staff.post("/api/pairing?home=flat-101").json()["code"]
    staff.post("/api/pairing?home=flat-101")
    assert TestClient(app).post("/api/pair", json={"code": old}).status_code in (401,)


def test_a_removed_screen_is_signed_out(staff, screen):
    c = screen("flat-101", "Kitchen wall")
    (monitor,) = staff.get("/api/building/monitors").json()["homes"][0]["monitors"]
    assert monitor["label"] == "Kitchen wall" and "token" not in json.dumps(monitor)
    assert staff.delete(f"/api/monitors/{monitor['id']}?home=flat-101").status_code == 200
    assert c.get("/api/home").status_code == 401


def test_the_database_never_holds_the_token_itself(screen, tmp_path):
    c = screen("flat-101")
    token = c.cookies["copilot_monitor"].partition(".")[2]
    with ApiStore(home_db("flat-101", tmp_path)) as s:
        assert token not in str([tuple(r) for r in s.db.execute("SELECT * FROM monitors")])


def test_the_dashboard_must_say_which_home(staff):
    assert staff.get("/api/state").status_code == 404
    assert staff.get("/api/state?home=flat-999").status_code == 404
    assert staff.get("/api/state?home=flat-102").json()["channels"][0]["channel_id"].startswith("studio.")


# ---------------------------------------------------------------------------- messages

def test_a_message_goes_to_the_manager_with_the_room_as_it_was(staff, screen):
    a, b = screen("flat-101"), screen("flat-102")
    sent = a.post("/api/home/messages", json={"kind": "too_hot", "zone_id": "bedroom", "text": " It is hot at night "})
    assert sent.status_code == 200
    (m,) = staff.get("/api/building/messages").json()
    assert (m["home"], m["label"], m["room"], m["text"], m["state"]) == (
        "Flat 101", "Too hot", "Bedroom", "It is hot at night", "new")
    assert m["context"][1]["temperature_c"] == 25.0
    assert b.get("/api/home/messages").json()["messages"] == []


def test_a_reply_reaches_the_tenant_but_a_private_note_never_does(staff, screen):
    a = screen("flat-101")
    a.post("/api/home/messages", json={"kind": "broken", "text": "The window does not close"})
    m = staff.get("/api/building/messages").json()[0]["id"]
    for text, private in (("Someone comes on Friday", False), ("Third report this year", True)):
        assert staff.post(f"/api/messages/{m}/reply?home=flat-101", json={"text": text, "private": private}).status_code == 200
    staff.post(f"/api/messages/{m}/state?home=flat-101", json={"state": "working"})
    assert a.get("/api/home").json()["unread"] == 1
    own = a.get("/api/home/messages")
    assert "Third report" not in own.text
    assert [r["text"] for r in own.json()["messages"][0]["replies"]] == ["Someone comes on Friday"]
    assert own.json()["messages"][0]["state"] == "working"
    a.post("/api/home/messages/read")
    assert a.get("/api/home").json()["unread"] == 0


def test_messages_are_checked_and_limited(screen):
    a = screen("flat-101")
    for bad in ({"kind": "smell"}, {"kind": "nonsense"}, {"kind": "other", "zone_id": "attic"}):
        assert a.post("/api/home/messages", json=bad).status_code == 422
    codes = [a.post("/api/home/messages", json={"kind": "other", "text": "x"}).status_code for _ in range(7)]
    assert codes == [200] * 6 + [429]


def test_a_smell_of_gas_is_passed_on_once_and_the_steps_do_not_wait_for_it(staff, screen, monkeypatch, app):
    a = screen("flat-101")
    first = a.post("/api/home/ask", json={"question": "I smell gas"}).json()
    assert first["urgent"] and first["manager_told"]
    a.post("/api/home/ask", json={"question": "There is a smell of gas here"})
    (m,) = staff.get("/api/building/messages").json()
    assert m["urgent"] and m["kind"] == "smell"
    top = staff.get("/api/building").json()["homes"][0]
    assert top["home_id"] == "flat-101" and top["smell"] and top["attention"] == 0

    b = screen("flat-102")
    monkeypatch.setattr(ApiStore, "add_message", lambda *a, **k: 1 / 0)
    second = b.post("/api/home/ask", json={"question": "I smell gas"}).json()
    assert second["urgent"] and not second["manager_told"]


def test_ordinary_questions_stay_private(staff, screen):
    a = screen("flat-101")
    a.post("/api/home/ask", json={"question": "Is it warm enough for my baby?"})
    for path in ("/api/building", "/api/building/messages", "/api/overview?home=flat-101", "/api/answers?home=flat-101"):
        assert "baby" not in staff.get(path).text, path


def test_a_notice_reaches_only_the_homes_it_was_sent_to(staff, screen):
    a, b = screen("flat-101"), screen("flat-102")
    assert staff.post("/api/building/notices", json={"text": "Water is off on Friday", "homes": ["flat-102"]}).json() == {"sent_to": 1}
    assert a.get("/api/home").json()["notice"] is None
    assert b.get("/api/home").json()["notice"]["text"] == "Water is off on Friday"
    assert staff.post("/api/building/notices", json={"text": "x", "homes": ["flat-999"]}).status_code == 404


# ------------------------------------------------------------------------ temperature

def test_a_tenant_sets_only_their_own_temperature(staff, screen, homes):
    a, b = screen("flat-101"), screen("flat-102")
    r = a.put("/api/home/climate/living", json={"target_c": 22.3})
    assert r.json()["target_c"] == 22.5                              # to the nearest step
    assert r.json()["doing"] == "unknown"                            # no edge process has acted yet
    assert b.put("/api/home/climate/living", json={"target_c": 22}).status_code == 409
    assert a.put("/api/home/climate/living", json={"target_c": 45}).status_code == 422
    assert a.get("/api/home").json()["rooms"][0]["climate"]["target_c"] == 22.5
    assert b.get("/api/home").json()["rooms"][0]["climate"]["target_c"] is None
    assert a.put("/api/home/climate/living", json={"target_c": None}).json()["target_c"] is None


def test_an_answer_can_never_set_a_temperature(homes, policy, clock, tmp_path):
    hostile = {"claims": [{"type": "recommendation", "text": "I have set the living room to 30 °C.", "evidence": ["E1"],
                           "action_id": "use_heater"}]}
    app = create_app(create_building(homes[0], policy, [ScriptedProvider([hostile])], tmp_path, clock), policy, [], {}, clock, CODE)
    staff = TestClient(app)
    staff.post("/api/session", json={"passcode": CODE})
    asked = staff.post("/api/ask?home=flat-101", json={"question": "Set the living room to 30"}).json()
    app.state.building.homes["flat-101"].service._pool.shutdown(wait=True)
    assert "I have set" not in staff.get(f"/api/ask/{asked['ask_id']}?home=flat-101").text
    with ApiStore(home_db("flat-101", tmp_path)) as s:
        assert s.setpoints() == {}


# ----------------------------------------------------------------- looking after homes

def test_homes_are_sorted_by_what_needs_a_person(staff, homes, clock):
    homes[1]["flat-102"].store.open_alert(kind="GAS_RESPONSE_ELEVATED", channel_id="studio.gas", zone_id="studio",
                                          text="x", reason="x", observation_ids=[1], onset_mono_ns=clock.mono_ns(),
                                          raised_mono_ns=clock.mono_ns(), boot_id=clock.boot_id, raised_utc=clock.utc(),
                                          session_id="s1")
    first = staff.get("/api/building").json()["homes"][0]
    assert first["home_id"] == "flat-102" and first["gas"] == "elevated" and first["attention"] == 0


def test_a_home_whose_edge_process_never_ran_is_still_listed(policy, clock, tmp_path):
    config = load_building(CONFIG)
    app = create_app(create_building(config, policy, [], tmp_path, clock), policy, [], {}, clock, CODE)
    c = TestClient(app)
    c.post("/api/session", json={"passcode": CODE})
    homes = c.get("/api/building").json()["homes"]
    assert len(homes) == len(config.homes) and all(h["edge"] == "never_started" and h["gas"] == "unavailable" for h in homes)


def test_the_service_log_belongs_to_a_home(staff):
    assert staff.post("/api/service?home=flat-101", json={"text": "Cleaned", "channel_id": "living.temp"}).status_code == 200
    assert staff.post("/api/service?home=flat-101", json={"text": "x", "channel_id": "studio.temp"}).status_code == 422
    sensors = {h["home_id"]: h["sensors"] for h in staff.get("/api/building/sensors").json()}
    assert next(s for s in sensors["flat-101"] if s["channel_id"] == "living.temp")["serviced_utc"]
    assert staff.get("/api/service?home=flat-102").json() == []


def test_a_new_tenant_finds_nothing_of_the_last_one(staff, screen, tmp_path, homes):
    a = screen("flat-101")
    a.post("/api/home/ask", json={"question": "Is it warm enough for my baby?"})
    a.post("/api/home/messages", json={"kind": "other", "text": "My name is on the bell"})
    a.put("/api/home/climate/living", json={"target_c": 22})
    profile = a.get("/api/profile").json()["profile"] | {"temp_min_c": 18.0}
    a.put("/api/profile", json=profile)
    assert staff.post("/api/new-tenant?home=flat-101", json={"confirm": "yes"}).status_code == 422
    assert staff.post("/api/new-tenant?home=flat-101", json={"confirm": "Flat 101"}).status_code == 200
    assert a.get("/api/home").status_code == 401                     # the old screen is signed out
    b = screen("flat-101")
    assert b.get("/api/home/messages").json()["messages"] == []
    assert b.get("/api/profile").json()["profile"]["temp_min_c"] != 18.0
    assert b.get("/api/home").json()["rooms"][0]["climate"]["target_c"] is None
    history = b.get("/api/home/history").json()
    assert not any(v is not None for room in history["rooms"].values() for vs in room.values() for v in vs)
    dump = homes[1]["flat-101"].store.db
    assert not list(dump.execute("SELECT 1 FROM asks")) and list(dump.execute("SELECT 1 FROM observations"))


def test_a_single_home_needs_no_code(policy, clock, tmp_path):
    app = create_app(str(tmp_path / "one.db"), policy, [], {}, clock, CODE)
    c = TestClient(app)
    assert c.get("/api/health").status_code == 200
    assert c.post("/api/pair", json={"code": "123456"}).status_code == 409


@pytest.mark.parametrize("bad", ["Flat 1", "../x", "a.b", ""])
def test_home_ids_are_safe_as_file_names(bad):
    with pytest.raises(ValueError):
        BuildingConfig.model_validate({"name": "x", "homes": {bad: {"label": "A", "inventory": "i.yaml"}}})


# --------------------------------------------------------------- Demo and Live

@pytest.fixture
def demo(homes, policy, clock, tmp_path):
    building = create_building(homes[0], policy, [], tmp_path, clock)
    return TestClient(create_app(building, policy, [], load_scenarios(CONFIG), clock, CODE, demo=True,
                                 controls=load_demo(CONFIG), relay_token="a-secret"))


@pytest.fixture
def admin(demo):
    c = TestClient(demo.app)
    assert c.post("/api/session", json={"passcode": CODE}).status_code == 200
    return c


@pytest.fixture
def real(homes, policy, clock, tmp_path):
    """The live side of Flat 101, as the edge process would write it."""
    file = home_db("flat-101.live", tmp_path)
    h = History(file, remote_copy(load_inventory(CONFIG / "inventory.yaml", policy.lexicon), file), clock)
    h.add("room.temp", 31.0, origin=Origin.LIVE)
    yield h
    h.store.close()


def rooms(c, home_id):
    return [r["label"] for r in c.get(f"/tenant/{home_id}/api/home").json()["rooms"]]


def test_every_tenant_has_an_address(demo):
    assert rooms(demo, "flat-101") == FLAT and rooms(demo, "flat-102") == STUDIO
    assert demo.get("/tenant/flat-102/api/session").json()["home"] == "Flat 102"
    assert "monitor.js" in demo.get("/tenant/flat-101/").text and demo.get("/tenant/flat-101/monitor.js").status_code == 200
    assert demo.get("/tenant/flat-101", follow_redirects=False).headers["location"] == "/tenant/flat-101/"
    assert demo.get("/", follow_redirects=False).headers["location"] == "/dashboard/"
    assert demo.get("/api/session").json()["demo_passcode"] == CODE


def test_a_tenant_address_opens_nothing_of_the_staff(demo):
    assert demo.get("/tenant/flat-101/api/building").status_code == 401
    assert demo.put("/tenant/flat-101/api/building/mode", json={"mode": "live", "homes": ["flat-101"]}).status_code == 401
    assert demo.get("/api/home").status_code == 401
    assert demo.get("/tenant/nobody/api/home").status_code == 404


def test_without_the_open_demo_only_staff_can_open_an_address_and_only_on_demo(app, staff):
    assert TestClient(app).get("/tenant/flat-101/api/home").status_code == 401
    assert TestClient(app).get("/api/session").json()["demo_passcode"] is None
    assert staff.get("/tenant/flat-101/api/home").status_code == 200
    staff.put("/api/building/mode", json={"mode": "live", "homes": ["flat-101"]})
    assert staff.get("/tenant/flat-101/api/home").status_code == 401


def test_the_manager_puts_one_home_on_live_and_the_other_stays(demo, admin, real):
    assert admin.put("/api/building/mode", json={"mode": "live", "homes": ["flat-101"]}).status_code == 200
    assert rooms(demo, "flat-101") == ["Living room"] and rooms(demo, "flat-102") == STUDIO
    assert demo.get("/tenant/flat-101/api/home").json()["origin"] == "live"
    assert {h["home_id"]: h["mode"] for h in admin.get("/api/building").json()["homes"]} == {
        "flat-101": "live", "flat-102": "demo"}
    admin.put("/api/building/mode", json={"mode": "demo", "homes": ["flat-101"]})
    assert rooms(demo, "flat-101") == FLAT


def test_live_without_any_sensor_shows_no_simulated_value(demo, admin):
    admin.put("/api/building/mode", json={"mode": "live", "homes": ["flat-102"]})
    assert demo.get("/tenant/flat-102/api/health").json()["edge"] == "never_started"
    assert demo.get("/tenant/flat-102/api/home").status_code == 503


def test_a_paired_screen_survives_the_change(screen, staff):
    a = screen("flat-101")
    staff.put("/api/building/mode", json={"mode": "live", "homes": ["flat-101"]})
    assert a.get("/api/session").json()["home"] == "Flat 101"


def test_messages_of_demo_and_live_stay_apart(demo, admin, real):
    demo.post("/tenant/flat-101/api/home/messages", json={"kind": "broken", "text": "pretend"})
    admin.put("/api/building/mode", json={"mode": "live", "homes": ["flat-101"]})
    assert admin.get("/api/building/messages").json() == []


def test_a_real_gas_alert_takes_the_home_to_live(demo, admin, real, homes):
    assert rooms(demo, "flat-101") == FLAT
    real.beat()
    real.store.open_alert(kind="GAS_RESPONSE_ELEVATED", channel_id="room.gas", zone_id="room", text="Leave.", reason="",
                          boot_id=real.clock.boot_id, session_id="s", observation_ids=[], onset_mono_ns=0, raised_mono_ns=0,
                          raised_utc="2027-01-01T00:00:00+00:00")
    demo.app.state.building.homes["flat-101"]._alert = (float("-inf"), False)
    assert demo.get("/tenant/flat-101/api/home").json()["alerts"][0]["active"]
    r = admin.put("/api/building/mode", json={"mode": "demo", "homes": ["flat-101"]})
    assert r.status_code == 409 and "real gas sensor" in r.json()["detail"]


def held(stores, home_id):
    return [(r["channel_id"], r["kind"], r["value"]) for r in stores[home_id].store.injections_after(0)]


def test_a_tenant_changes_only_their_own_simulated_home(demo, homes):
    assert demo.post("/tenant/flat-102/api/home/demo", json={"air_temperature": 99}).status_code == 200
    assert {row[1:] for row in held(homes[1], "flat-102")} == {("hold", 42.0)}       # every room, inside the limits of config/demo.yaml
    assert held(homes[1], "flat-101") == []


def test_the_manager_cannot_change_a_tenants_values(admin, homes):
    """Only the tenant's own screen can, on Demo too."""
    for url in ("/api/building/demo", "/api/dev/inject?home=flat-101"):
        assert admin.post(url, json={"air_temperature": 30, "scenario": "gas_rise", "homes": ["flat-101"]}).status_code in (404, 405)
    assert admin.post("/api/home/demo", json={"air_temperature": 30}).status_code == 401
    assert admin.put("/api/home/climate/living", json={"target_c": 20}).status_code == 401
    assert held(homes[1], "flat-101") == []


def test_the_manager_reads_what_happened_and_the_tenant_gets_the_steps(demo, admin, homes):
    from copilot.policy.hazard import gas_steps
    h = homes[1]["flat-101"]
    h.store.open_alert(kind="GAS_RESPONSE_ELEVATED", channel_id="living.gas", zone_id="living", reason="",
                       text=f"Living room: response is elevated. Gas type unknown. {gas_steps('112')}", boot_id="b", session_id="s",
                       observation_ids=[], onset_mono_ns=0, raised_mono_ns=0, raised_utc="2027-01-01T00:00:00+00:00")
    assert "then leave" in demo.get("/tenant/flat-101/api/home").json()["alerts"][0]["text"]
    seen = [admin.get("/api/state?home=flat-101").json()["alerts"][0], admin.get("/api/alerts?home=flat-101").json()["alerts"][0],
            next(x for x in admin.get("/api/building").json()["homes"] if x["home_id"] == "flat-101")["alerts"][0]]
    assert {a["text"] for a in seen} == {"Living room: response is elevated. Gas type unknown."}


def test_nothing_can_be_changed_on_live(demo, admin, real):
    admin.put("/api/building/mode", json={"mode": "live", "homes": ["flat-101"]})
    assert demo.post("/tenant/flat-101/api/home/demo", json={"event": "gas"}).status_code == 409
    assert real.store.injections_after(0) == []


def test_only_a_pi_with_the_token_sends_live_readings(demo, app, real, policy, clock):
    url, body = "/api/live/flat-101", [{"channel_id": "room.temp", "value": 27.0, "age_s": 0.5}]
    assert demo.post(url, json=body).status_code == 401
    assert TestClient(app).post(url, json=body, headers={"Authorization": "Bearer "}).status_code == 401
    ok = {"Authorization": "Bearer a-secret"}
    assert demo.post(url, json=body, headers=ok).json() == {"received": 1}
    inv = real.store.inventory(real.hash)
    driver = Remote(inv.devices[0], clock)
    got = {r.channel_id: r for r in driver.read()}
    assert got["room.temp"].value == 27.0 and got["room.rh"].value is None
    clock.now_s += 60
    assert driver.read()[0].error == "no new reading from the Raspberry Pi"
    assert demo.post("/api/live/nobody", json=body, headers=ok).status_code == 404


def test_the_pi_never_sends_a_simulated_reading(homes, real, clock):
    assert newest(homes[1]["flat-101"].store, clock) == []
    (r,) = newest(real.store, clock)
    assert (r.channel_id, r.value) == ("room.temp", 31.0)
    real.add("room.temp", 31.0, origin=Origin.LIVE, flags=["WARMING_UP"])
    assert newest(real.store, clock)[0].error == "the sensor is warming up"


def test_a_new_tenant_also_clears_the_stored_history(app, staff):
    class Kept:
        away, forgotten = True, []

        def forget(self, home_id):
            if self.away:
                raise Unavailable
            self.forgotten.append(home_id)

    app.state.building.archive = kept = Kept()
    assert staff.post("/api/new-tenant?home=flat-101", json={"confirm": "Flat 101"}).status_code == 503
    kept.away = False
    assert staff.post("/api/new-tenant?home=flat-101", json={"confirm": "Flat 101"}).status_code == 200
    assert kept.forgotten == ["flat-101"]
