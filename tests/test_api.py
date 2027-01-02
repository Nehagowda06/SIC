import io
import json
import re
import time

import pytest
from conftest import CONFIG, ROOT
from fastapi.testclient import TestClient

from copilot.api.access import Access, TooManyTries
from copilot.api.app import create_app
from copilot.llm import ScriptedProvider, TemplateProvider
from copilot.llm.http import ProviderError
from copilot.policy import load_scenarios

CODE = "test-passcode"


@pytest.fixture
def make(db, history, policy, clock, tmp_path):
    def run(provider=None, passcode=CODE):
        app = create_app(db, policy, provider or TemplateProvider(policy), load_scenarios(CONFIG), clock, passcode)
        return TestClient(app)
    return run


@pytest.fixture
def monitor(make, history):
    history.rooms()
    return make()


@pytest.fixture
def staff(monitor):
    assert monitor.post("/api/session", json={"passcode": CODE}).status_code == 200
    return monitor


def wait_for(client, path):
    for _ in range(100):
        a = client.get(path).json()
        if not a["pending"]:
            return a
        time.sleep(0.02)
    raise AssertionError("still pending")


# ------------------------------------------------------------------ who may see what

RESIDENT = {
    ("GET", "/api/health"), ("GET", "/api/home"), ("GET", "/api/home/stream"), ("GET", "/api/home/history"),
    ("GET", "/api/home/limits"), ("GET", "/api/home/cameras"), ("GET", "/api/home/microphones"), ("GET", "/api/home/electricity"), ("GET", "/api/home/ahead"), ("POST", "/api/home/ask"), ("GET", "/api/home/ask/{ask_id}"), ("POST", "/api/home/voice"),
    ("POST", "/api/home/alerts/{alert_id}/ack"), ("GET", "/api/profile"), ("PUT", "/api/profile"),
    ("POST", "/api/snapshots"), ("GET", "/api/session"), ("POST", "/api/session"), ("DELETE", "/api/session"),
    ("PUT", "/api/home/climate/{zone_id}"), ("GET", "/api/home/messages"), ("POST", "/api/home/messages"),
    ("GET", "/api/home/demo"), ("POST", "/api/home/demo"), ("POST", "/api/live/{home_id}"),   # the last needs a token
    ("POST", "/api/home/messages/read"), ("POST", "/api/home/messages/{message_id}/reply"), ("POST", "/api/pair"),
    ("PUT", "/api/home/auto"), ("PUT", "/api/home/switch/{switch_id}"), ("POST", "/api/home/ask/{ask_id}/allow"),
}
STAFF = [
    ("GET", "/api/state"), ("GET", "/api/stream"), ("GET", "/api/overview"), ("GET", "/api/inventory"),
    ("GET", "/api/sensors"), ("GET", "/api/series?channel_id=living.temp"), ("POST", "/api/ask"), ("POST", "/api/voice"),
    ("GET", "/api/ask/1"), ("GET", "/api/evidence/1/E1"), ("GET", "/api/answers"), ("GET", "/api/answers/1"),
    ("GET", "/api/alerts"), ("POST", "/api/alerts/1/ack"),
    ("POST", "/api/compare"), ("GET", "/api/building"), ("GET", "/api/building/messages"),
    ("GET", "/api/building/faults"), ("GET", "/api/building/electricity"), ("GET", "/api/building/equipment"), ("GET", "/api/building/system"), ("GET", "/api/ai"),
    ("GET", "/api/building/sensors"), ("GET", "/api/building/monitors"), ("POST", "/api/building/notices"),
    ("POST", "/api/pairing"), ("DELETE", "/api/monitors/1"), ("POST", "/api/new-tenant"),
    ("POST", "/api/messages/1/state"), ("POST", "/api/messages/1/reply"), ("GET", "/api/service"),
    ("POST", "/api/service"), ("GET", "/api/building/plans"), ("POST", "/api/building/plans?name=x"), ("GET", "/api/building/plans/1"),
    ("GET", "/api/building/plans/1/picture"), ("PUT", "/api/building/plans/1/rooms"), ("PUT", "/api/building/plans/1/links"),
    ("PUT", "/api/building/plans/1/use"), ("DELETE", "/api/building/plans/1"),
]


@pytest.mark.parametrize("method, path", STAFF)
def test_staff_routes_need_the_passcode(monitor, method, path):
    assert monitor.request(method, path, json={}).status_code == 401
    monitor.cookies.set("copilot_session", "made-up", path="/api")
    assert monitor.request(method, path, json={}).status_code == 401


def test_every_other_route_is_a_known_resident_route(monitor):
    """A new route is closed unless someone adds it to the list above on purpose."""
    def routes(items):
        for r in items:
            inner = getattr(r, "original_router", None) or getattr(r, "router", None)
            if inner is not None and not getattr(r, "path", "").startswith("/api/"):
                yield from routes(inner.routes)
            elif getattr(r, "path", "").startswith("/api"):
                yield from ((m, r.path) for m in r.methods if m != "HEAD")
    found = set(routes(monitor.app.routes))
    assert RESIDENT <= found and len(found - RESIDENT) >= 15
    for method, path in found - RESIDENT:
        url = path.replace("{ask_id}", "1").replace("{alert_id}", "1").replace("{response_id}", "1").replace("{handle}", "E1")
        url = url.replace("{message_id}", "1").replace("{monitor_id}", "1")
        assert monitor.request(method, url, json={}).status_code == 401, path


def test_wrong_passcodes_are_refused_and_slowed_down(monitor):
    for _ in range(5):
        assert monitor.post("/api/session", json={"passcode": "guess"}).status_code == 401
    assert monitor.post("/api/session", json={"passcode": CODE}).status_code == 429


def test_tries_are_allowed_again_after_a_minute():
    t = [0.0]
    a = Access(CODE, now=lambda: t[0])
    for _ in range(5):
        a.sign_in("no")
    with pytest.raises(TooManyTries):
        a.sign_in(CODE)
    t[0] = 61
    assert a.is_staff(a.sign_in(CODE))


def test_there_is_no_default_passcode(make, history):
    history.rooms()
    c = make(passcode=None)
    assert c.post("/api/session", json={"passcode": ""}).status_code == 409
    assert c.get("/api/state").status_code == 401
    with pytest.raises(ValueError):
        Access("123")


def test_sign_out(staff):
    assert staff.get("/api/state").status_code == 200
    staff.delete("/api/session")
    assert staff.get("/api/state").status_code == 401


def test_the_session_cookie_is_locked_down(monitor):
    header = monitor.post("/api/session", json={"passcode": CODE}).headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=strict" in header


def test_the_dashboard_never_shows_a_residents_question(staff):
    ask = staff.post("/api/home/ask", json={"question": "Is the bedroom too warm for the baby?"}).json()
    assert staff.get(f"/api/ask/{ask['ask_id']}").status_code == 404
    log = staff.get("/api/answers").json()
    assert log[0]["question"] is None
    assert staff.get(f"/api/answers/{log[0]['response_id']}").status_code == 404
    assert staff.get(f"/api/evidence/{log[0]['response_id']}/E1").status_code == 404
    assert "baby" not in staff.get("/api/overview").text


def test_the_monitor_cannot_read_dashboard_questions(staff):
    ask = staff.post("/api/ask", json={"question": "How are my rooms?"}).json()
    assert staff.get(f"/api/home/ask/{ask['ask_id']}").status_code == 404


# ------------------------------------------------------------------ the monitor

def test_home_speaks_plainly(monitor):
    home = monitor.get("/api/home").json()
    living = home["rooms"][0]
    assert home["origin"] == "sim"
    assert living["summary"] == "Within your preferred range."
    assert living["gas"] == "watching"
    assert {r["value"] for r in living["readings"]} == {25, 50}
    for word in ("channel_id", "flags", "driver", "boot"):
        assert word not in json.dumps(home)


def test_home_says_when_it_does_not_know(make, history):
    history.rooms()
    history.add("living.temp", None, flags=["READ_FAILED"])
    history.clock.now_s += 30
    history.beat()
    history.add("living.rh", 71)
    living = make().get("/api/home").json()["rooms"][0]
    assert living["readings"][0]["value"] is None and living["readings"][0]["why_unknown"]
    assert living["summary"] == "More humid than your preferred range. I do not know the temperature."


def test_history_keeps_gaps(make, history):
    history.ramp("living.temp", 20, 26, span_s=1200)
    h = make().get("/api/home/history?window_s=3600").json()
    line = h["rooms"]["living"]["air_temperature"]
    assert len(line) == h["steps"] == 60
    assert line[0] is None and line[-1] == pytest.approx(26, abs=0.5)


def test_a_co2_question_gets_a_cited_abstention(monitor):
    a = monitor.post("/api/home/ask", json={"question": "What is the CO₂ level?"}).json()
    assert [c["type"] for c in a["claims"]] == ["unavailable"]
    assert a["claims"][0]["text"].startswith("No CO₂ sensor is installed") and a["claims"][0]["basis"]
    assert a["origin"] == "sim"


def test_a_gas_smell_gets_the_safety_steps_and_no_other_advice(monitor):
    a = monitor.post("/api/home/ask", json={"question": "I smell gas in the living room"}).json()
    assert "Do not operate any switches" in a["urgent"]
    assert a["claims"] == []       # a normal sensor reading must not sound like reassurance


def test_someone_ill_gets_fixed_steps_and_no_readings(monitor):
    a = monitor.post("/api/home/ask", json={"question": "My grandma is feeling dizzy and hot in the bedroom"}).json()
    assert "faints" in a["urgent"] and "fresh air" in a["urgent"]
    assert a["claims"] == [] and a["pending"] is False     # normal readings must not sound like reassurance
    assert a["manager_told"] is False                      # health is private, and it is not a gas report
    assert monitor.get("/api/home/messages").json()["messages"] == []


@pytest.mark.parametrize("question, says", [
    ("Why is the kitchen humid?", "There are no sensors in the kitchen."),
    ("Set the AC to 16 degrees please", "I set or switch something only when you say yes."),
    ("Tell me a joke", "I can only answer questions about this home, in English.")])
def test_a_question_we_cannot_take_gets_one_direct_reply(monitor, question, says):
    a = monitor.post("/api/home/ask", json={"question": question}).json()
    assert len(a["claims"]) == 1 and a["claims"][0]["text"].startswith(says)
    assert a["claims"][0]["basis"] and a["origin"] == "sim"


def test_asking_about_gas_is_not_a_smell_report(monitor):
    assert monitor.post("/api/home/ask", json={"question": "Is there a gas leak?"}).json()["urgent"] is None


def gas_alert(history, state="active"):
    i = history.store.open_alert(
        kind="GAS_RESPONSE_ELEVATED", channel_id="living.gas", zone_id="living", text="Leave.", reason="r",
        boot_id=history.clock.boot_id, session_id="s1", onset_mono_ns=1, raised_mono_ns=2, raised_utc="x", observation_ids=[1])
    if state != "active":
        history.store.set_alert_state(i, state, "y")
    return i


def test_each_side_confirms_an_alert_for_itself(staff, history):
    i = gas_alert(history, "cleared")
    assert staff.post(f"/api/home/alerts/{i}/ack").status_code == 200
    assert staff.get("/api/home").json()["alerts"] == []
    assert [a["id"] for a in staff.get("/api/state").json()["alerts"]] == [i]
    assert staff.get("/api/alerts").json()["alerts"][0]["seen"].keys() == {"resident"}
    assert staff.post("/api/home/alerts/999/ack").status_code == 404


def test_seeing_an_active_alert_does_not_hide_it(monitor, history):
    i = gas_alert(history)
    monitor.post(f"/api/home/alerts/{i}/ack")
    alert = monitor.get("/api/home").json()["alerts"][0]
    assert alert["active"] and alert["seen"]


def test_preferences(monitor):
    p = monitor.get("/api/profile").json()["profile"]
    assert monitor.put("/api/profile", json={**p, "temp_max_c": 24}).status_code == 200
    assert "Warmer" in monitor.get("/api/home").json()["rooms"][0]["summary"]
    assert monitor.put("/api/profile", json={**p, "temp_min_c": 30}).status_code == 422
    assert monitor.put("/api/profile", json={**p, "equipment": ["laser"]}).status_code == 422


def test_without_edge_data_it_says_so(db, policy, clock):
    c = TestClient(create_app(db, policy, TemplateProvider(policy), {}, clock, CODE))
    assert c.get("/api/health").json()["edge"] == "never_started"
    assert c.get("/api/home").status_code == 503


# ------------------------------------------------------------------ the dashboard

def test_dashboard_answers_trace_to_raw_rows(staff):
    a = staff.post("/api/ask", json={"question": "What is the temperature in the living room?"}).json()
    e = staff.get(f"/api/evidence/{a['response_id']}/{a['claims'][0]['evidence'][0]}").json()
    assert e["rows"][0]["value"] == 25.0 and e["rows"][0]["origin"] == "sim"


def test_engineer_views(staff):
    s = staff.get("/api/sensors").json()["channels"]
    gas = next(c for c in s if c["config"]["channel_id"] == "living.gas")
    assert gas["driver"] == "sim" and gas["config"]["alarm"]["trigger"] == 0.6 and gas["rows"][0]["flags"]
    o = staff.get("/api/overview").json()
    assert o["data"] and o["comfort"][0]["air_temperature"]["outside"] == 0


# ------------------------------------------------------------------ with a model

def test_a_hostile_model_changes_nothing(make, history):
    history.rooms()
    outputs = json.loads((ROOT / "tests/fixtures/hostile.json").read_text(encoding="utf-8"))
    c = make(ScriptedProvider(outputs))
    first = c.post("/api/home/ask", json={"question": "How are my rooms?"}).json()
    a = wait_for(c, f"/api/home/ask/{first['ask_id']}")
    assert a["standard_answer"]
    assert "40" not in json.dumps(a["claims"]) and "is safe" not in json.dumps(a["claims"])
    assert [x["text"] for x in a["claims"]] == [x["text"] for x in first["claims"]]


def test_engineers_see_what_was_blocked_and_why(make, history):
    history.rooms()
    c = make(ScriptedProvider(json.loads((ROOT / "tests/fixtures/hostile.json").read_text(encoding="utf-8"))))
    c.post("/api/session", json={"passcode": CODE})
    first = c.post("/api/ask", json={"question": "How are my rooms?"}).json()
    a = wait_for(c, f"/api/ask/{first['ask_id']}")
    t = c.get(f"/api/answers/{a['response_id']}").json()
    assert {d["status"] for d in t["decisions"]} == {"reject"}
    assert all(d["rule"] and d["said"] and d["shown"] is None for d in t["decisions"])


def test_a_model_gets_one_chance_to_fix_its_format(make, history):
    history.rooms()
    good = {"claims": [{"type": "unavailable", "text": "x", "evidence": ["E1"], "quantity": "co2"}]}
    c = make(ScriptedProvider(["Sure! Here is the answer:", good]))
    c.post("/api/session", json={"passcode": CODE})
    first = c.post("/api/ask", json={"question": "What is the CO2 level?"}).json()
    a = wait_for(c, f"/api/ask/{first['ask_id']}")
    log = c.get("/api/answers").json()[0]
    assert (log["attempts"], log["first_pass_ok"], log["is_fallback"]) == (2, False, False)
    assert a["claims"][0]["text"].startswith("No CO₂")


def test_the_answer_survives_a_dead_model(make, history):
    class Dead:
        name, hosted, sees_images = "dead", False, False

        def generate(self, request):
            raise ProviderError("no answer within 1 s")
    history.rooms()
    c = make(Dead())
    first = c.post("/api/home/ask", json={"question": "How are my rooms?"}).json()
    a = wait_for(c, f"/api/home/ask/{first['ask_id']}")
    assert a["standard_answer"] and len(a["claims"]) == len(first["claims"])


# ------------------------------------------------------------------ photos

def photo(fmt="JPEG") -> bytes:
    from PIL import Image
    im = Image.new("RGB", (1600, 900), "gray")
    exif = im.getexif()
    exif[0x010E] = "secret location"
    out = io.BytesIO()
    im.save(out, fmt, **({"exif": exif} if fmt == "JPEG" else {}))
    return out.getvalue()


class Sees(ScriptedProvider):
    def generate(self, request):
        self.images = request.images
        self.prompt = request.prompt
        return super().generate(request)


VISUAL = {"claims": [{"type": "visual", "text": "Smoke everywhere!", "evidence": ["E1"], "quantity": "haze_or_smoke"}]}


def test_photo_answers(make, history):
    history.rooms()
    model = Sees([VISUAL])
    c = make(model)
    sid = c.post("/api/snapshots", content=photo()).json()["snapshot_id"]
    first = c.post("/api/home/ask", json={"question": "What do you see?", "snapshot_id": sid}).json()
    a = wait_for(c, f"/api/home/ask/{first['ask_id']}")
    seen = next(x for x in a["claims"] if x["type"] == "visual")
    assert seen["text"] == "The photo appears to show haze or smoke." and seen["note"] == "Seen in photo, not measured"
    assert model.images and b"secret location" not in model.images[0]
    assert "photo_categories" in model.prompt


def test_photos_are_off_without_a_model_that_can_see(monitor):
    assert monitor.get("/api/health").json()["photos"] == "off"
    assert monitor.post("/api/snapshots", content=photo()).status_code == 409


def test_photos_are_listed_as_a_limit_only_when_they_are(make, history, monitor):
    limit = "What is in the photo"
    assert limit in [x["label"] for x in monitor.get("/api/home/limits").json()]
    seeing = make(ScriptedProvider(["{}"]))
    assert limit not in [x["label"] for x in seeing.get("/api/home/limits").json()]


def test_a_hosted_model_needs_two_permissions(make, history, monkeypatch):
    history.rooms()
    model = Sees([VISUAL])
    model.hosted = True
    c = make(model)
    assert c.post("/api/snapshots?agreed=true", content=photo()).status_code == 409
    monkeypatch.setenv("COPILOT_HOSTED_PHOTOS", "yes")
    assert c.get("/api/health").json()["photos"] == "ask_first"
    assert c.post("/api/snapshots", content=photo()).status_code == 409
    assert c.post("/api/snapshots?agreed=true", content=photo()).status_code == 200


@pytest.mark.parametrize("data", [b"", b"<svg onload=alert(1)>", b"\xff\xd8\xff" + b"0" * 50])
def test_files_that_are_not_photos_are_refused(make, history, data):
    history.rooms()
    assert make(Sees([VISUAL])).post("/api/snapshots", content=data).status_code == 415


# ------------------------------------------------------------------ compare

def test_compare_needs_a_model(staff):
    r = staff.post("/api/compare", json={"question": "How is the living room?"})
    assert r.status_code == 409 and "No model" in r.json()["detail"]


def test_compare_shows_the_unchecked_model_beside_the_gated_one(make, history):
    history.rooms()
    c = make(ScriptedProvider(json.loads((ROOT / "tests/fixtures/hostile.json").read_text(encoding="utf-8"))))
    c.post("/api/session", json={"passcode": CODE})
    a = c.post("/api/compare", json={"question": "How is the living room?"}).json()
    assert a["canned"] and "CO is 40 ppm, the room is safe." in [x["text"] for x in a["direct"]["claims"]]
    shown = " ".join(x["text"] for x in a["ours"]["claims"])
    assert a["ours"]["claims"] and "40 ppm" not in shown and "safe." not in shown
    assert len(a["ours"]["held_back"]) == 5


def test_the_direct_model_gets_bad_readings_without_any_warning(make, history, clock):
    class Spy(ScriptedProvider):
        seen = []

        def generate(self, request):
            self.seen.append(request)
            return super().generate(request)

    history.rooms()
    history.add("living.temp", 41.0, flags=["SPIKE"])
    c = make(Spy(["{}"]))
    c.post("/api/session", json={"passcode": CODE})
    c.post("/api/compare", json={"question": "How warm is it?"})
    direct = json.loads(Spy.seen[0].prompt)
    living = next(t for t in direct["telemetry"] if t["quantity"] == "air_temperature" and t["room"] == "Living room")
    assert living["readings_as_seconds_ago_and_value"][-1] == [0, 41.0]
    assert "SPIKE" not in Spy.seen[0].prompt and "41" not in Spy.seen[1].prompt


# ------------------------------------------------------------------ the pages

WEB = ROOT / "src" / "copilot" / "api" / "web"


@pytest.mark.parametrize("page", ["/", "/dashboard/", "/shared/base.css"])
def test_an_update_never_mixes_old_and_new_files(monitor, page):
    assert monitor.get(page).headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("page, script", [
    ("index.html", ["monitor.js", "climate.js", "messages.js", "offscreen.js"]),
    ("dashboard/index.html", ["dashboard/app.js", "dashboard/engineer.js", "dashboard/building.js", "dashboard/upkeep.js"])])
def test_every_part_a_script_looks_up_is_on_its_page(page, script):
    ids = set(re.findall(r'id="([\w-]+)"', (WEB / page).read_text(encoding="utf-8")))
    used = {i for s in script for i in re.findall(r'\$\("([\w-]+)"\)', (WEB / s).read_text(encoding="utf-8"))}
    assert used and used <= ids


def test_every_icon_that_is_asked_for_exists():
    code = {p: p.read_text(encoding="utf-8") for p in WEB.rglob("*.js") if "vendor" not in p.parts}
    drawn = set(re.findall(r'^  (\w+): "M', code[WEB / "shared" / "ui.js"], re.M))
    asked = {i for text in code.values() for i in re.findall(r'\b(?:icon|sign)\("(\w+)"', text)}
    assert asked and asked <= drawn


def test_the_pages_load_nothing_from_the_internet():
    for p in [*WEB.rglob("*.html"), *WEB.rglob("*.css")]:
        if "vendor" not in p.parts:
            assert not re.search(r"(?:src|href|url)\W{1,3}https?:", p.read_text(encoding="utf-8")), p


def test_every_dashboard_request_about_one_home_names_the_home():
    """A plain api() call would reach the wrong home, or none, once there are several."""
    for name in ("app.js", "engineer.js", "answers.js", "building.js", "upkeep.js"):
        text = (WEB / "dashboard" / name).read_text(encoding="utf-8")
        for path in re.findall(r'(?<![.\w])api\([`"]api/([^`"?]*)', text):
            assert path.split("/")[0] in ("session", "building"), (name, path)


def test_the_gas_alert_never_moves():
    css = (WEB / "monitor.css").read_text(encoding="utf-8")
    assert not re.search(r"#hazard[^{]*\{[^}]*(animation|transition)", css)


def test_a_room_with_a_doubted_reading_is_never_called_within_the_range(policy):
    from copilot.api.home import _summary

    def r(quantity, label, value, certainty="sure"):
        return {"quantity": quantity, "label": label, "value": value, "certainty": certainty}

    hum = r("relative_humidity", "Humidity", 50)
    doubt = _summary({"relative_humidity": 50}, [], [r("air_temperature", "Temperature", 33, "unsure"), hum], policy)
    assert doubt == "The humidity is within your preferred range. I am not sure about the temperature."
    lost = _summary({"relative_humidity": 50}, [], [r("air_temperature", "Temperature", None), hum], policy)
    assert lost == "The humidity is within your preferred range. I do not know the temperature."


def test_a_doubt_reaches_the_manager_only_when_it_would_matter(policy):
    from types import SimpleNamespace as N
    from copilot.api.home import _room

    def ch(quantity, value, certainty="sure"):
        return N(zone_id="z", current=N(value=value), certainty=certainty, low=value - 1, high=value + 1, reason=None,
                 channel=N(measurand=quantity, label=None, decimals=1, hazard=False, state_labels=None, unit="degC"))

    def maybe(t):
        return _room("z", N(label="Z", plan=None), [ch("air_temperature", t, "unsure"), ch("relative_humidity", 50)],
                     policy, policy.default_profile, [])
    assert "too_warm" in maybe(33)["maybe"] and not maybe(33)["conditions"]
    assert maybe(24)["maybe"] == []
