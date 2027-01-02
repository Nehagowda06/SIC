"""Cameras in shared places: what counts as a change, what is never kept, and who may do what. No real camera and no model is used."""

import threading
import time

import numpy as np
import pytest
from conftest import CONFIG, FakeClock, History
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_engineer import CODE

from copilot.api import cameras, engineer
from copilot.api.app import create_app, create_building
from copilot.api.cameras import Cameras, NotNow, Round, Snapshot, Stream, inside, judge, open_source
from copilot.api.eyes import Named
from copilot.api.work import Caretaker
from copilot.contracts import BuildingConfig
from copilot.contracts.camera import CameraConfig, Spot, ViewRule
from copilot.policy import load_cameras, load_inventory
from copilot.quality import view as look
from copilot.store import home_db

RULES = load_cameras(CONFIG)
RULE = RULES.view
HIGH, WIDE = 192, 256
NOTE = {"note": "drawn for a test"}


def config(**more):
    return CameraConfig(**({"camera_id": "corridor", "zone_id": "corridor", "shared": True, "people_told": True, "source": "recording:nowhere"} | NOTE | more))


# ------------------------------------------------------------------ pure functions

def grid(high=20, wide=30, seed=1):
    v = np.random.default_rng(seed).normal(size=(high, wide, 32))
    return v / np.linalg.norm(v, axis=2, keepdims=True)


def test_a_new_and_a_missing_thing_are_seen_at_their_place_and_light_is_not():
    known, now = grid(), grid()
    now[5:9, 10:15] = grid(4, 5, seed=2)
    for a, b in ((now, known), (known, now)):
        (spot,) = look.spots(look.difference(a, [b]), RULE)
        assert look.same_place(spot, Spot(x=10 / 30, y=5 / 20, width=5 / 30, height=4 / 20, apart=1))
    assert look.spots(look.difference(known, [known]), RULE) == []
    other_light = known + 0.3 * grid(seed=5)[:1, :1]              # everything looks a little different, in the same way
    other_light /= np.linalg.norm(other_light, axis=2, keepdims=True)
    assert look.spots(look.difference(other_light, [known]), RULE) == []
    assert look.spots(look.difference(np.roll(known, 1, axis=1), [known])[1:-1, 1:-1], RULE) == []       # it shook by one spot


def test_a_wall_that_is_plain_white_says_nothing_and_another_known_picture_may_help():
    p = np.full((200, 300, 3), 120, np.uint8)
    p[:80, :120] = 255
    lost = look.blank(p, 20, 30)
    assert lost[:8, :12].all() and lost.sum() == 96
    known, white = grid(), grid()
    white[:8, :12] = 0
    assert look.spots(look.difference(white, [known]), RULE) == look.spots(look.difference(known, [white]), RULE) == []
    now = grid()
    now[1:6, 1:6] = grid(5, 5, seed=2)
    assert look.spots(look.difference(now, [white]), RULE) == [] and look.spots(look.difference(now, [white, known]), RULE)


def test_one_known_picture_that_fits_is_enough():
    a, b = grid(seed=1), grid(seed=2)
    assert look.spots(look.difference(b, [a, b]), RULE) == []


def scene(seed=1):
    """A picture with some structure."""
    small = np.random.default_rng(seed).integers(40, 210, size=(HIGH // 8, WIDE // 8, 3))
    return np.kron(small, np.ones((8, 8, 1))).astype(np.uint8)


def film(picture, n=12, seed=0):
    r = np.random.default_rng(seed)
    return [np.clip(picture + r.normal(0, 1.5, picture.shape), 0, 255).astype(np.uint8) for _ in range(n)]


def test_whoever_walks_past_is_not_in_a_still_picture():
    empty, frames = scene(), film(scene())
    for n in (3, 4, 5):
        frames[n][40:160, 40 * (n - 2):40 * (n - 2) + 30] = 255
    assert np.abs(look.still(frames).astype(int) - empty).max() < 8
    assert not look.restless(frames, look.still(frames), RULE).any()


def test_somebody_who_stays_and_moves_a_little_is_noticed_and_a_thing_is_not():
    left = film(scene())
    for f in left:
        f[60:140, 100:150] = 30
    assert not look.restless(left, look.still(left), RULE).any()
    stays = film(scene())
    for n, f in enumerate(stays):
        f[60:140, 100 + 8 * (n % 3):150 + 8 * (n % 3)] = 30
    assert look.restless(stays, look.still(stays), RULE).any()


def test_what_a_camera_that_cannot_see_looks_like():
    p, sharp = scene(), look.sharpness(scene())
    assert look.sight(p, sharp, np.zeros((5, 5)), RULE) == "fine"
    assert look.sight((p * 0.05).astype(np.uint8), sharp, None, RULE) == "dark"
    assert look.sight(np.full_like(p, 120), sharp, None, RULE) == "covered"
    soft = np.kron(np.random.default_rng(3).integers(40, 210, size=(3, 4, 3)), np.ones((64, 64, 1))).astype(np.uint8)
    assert look.sight(soft, sharp, None, RULE) == "blurred"
    assert look.sight(p, sharp, np.ones((5, 5)), RULE) == "other_view"
    assert look.frozen([p, p, p]) and not look.frozen(film(p, 3))


# ------------------------------------------------------------------ what is allowed

@pytest.mark.parametrize("wrong", [{"shared": False}, {"people_told": False}, {"source": "rtsp://me:secret@10.0.0.5/a"}, {"source": "https://example.org/a.jpg"},
                                   {"source": "recording:x", "note": None}, {"camera_id": "../x"}])
def test_an_entry_that_breaks_a_rule_is_refused(wrong):
    with pytest.raises(ValidationError):
        config(**wrong)


@pytest.mark.parametrize("source", ["http://example.org/a.jpg", "http://8.8.8.8/a.jpg", "rtsp://camera.local/1", "http://0.0.0.0/a", "http://224.0.0.1/a"])
def test_only_addresses_inside_the_building(source):
    with pytest.raises(ValueError):
        inside(source)
    with pytest.raises(ValueError):
        open_source(config(source=source))


def test_a_snapshot_camera_is_only_asked_for_its_picture_and_never_followed_elsewhere(monkeypatch):
    import http.server

    cv2 = pytest.importorskip("cv2")
    asked, picture = [], cv2.imencode(".png", scene())[1].tobytes()

    class Camera(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.command, self.path, self.headers.get("Authorization")))
            self.send_response(302 if self.path == "/away" else 200)
            if self.path == "/away":
                self.send_header("Location", "/snap")
            self.end_headers()
            if self.path == "/snap":
                self.wfile.write(picture)

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Camera)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("COPILOT_CAMERA_LOGIN_CORRIDOR", "a:b")
        at = f"http://127.0.0.1:{server.server_port}"
        assert np.array_equal(Snapshot(config(source=f"{at}/snap")).picture(0, threading.Event()), scene())
        with pytest.raises(ConnectionError):
            Snapshot(config(source=f"{at}/away")).picture(0, threading.Event())
    finally:
        server.shutdown()
    assert asked == [("GET", "/snap", "Basic YTpi"), ("GET", "/away", "Basic YTpi")]


def test_no_file_of_the_cameras_can_write_to_one():
    source = "".join((CONFIG.parent / "src/copilot/api" / n).read_text(encoding="utf-8") for n in ("cameras.py", "eyes.py"))
    assert "VideoWriter" not in source and "method=" not in source and "data=" not in source


# ------------------------------------------------------------------ one camera, with stand-ins

class FakeEyes:
    """Values made from the picture itself. `there` says that somebody is in view."""

    there = False

    def values(self, picture):
        h, w = HIGH // 16, WIDE // 16
        v = picture[:h * 16, :w * 16].astype(float).reshape(h, 16, w, 16, 3).transpose(0, 2, 1, 3, 4)[:, :, ::4, ::4].reshape(h, w, -1)
        v = v - v.mean(axis=2, keepdims=True) + 1e-3 * np.arange(48)
        return v / np.linalg.norm(v, axis=2, keepdims=True)

    def people(self, picture, sure):
        return [Spot(x=0, y=0, width=0.1, height=0.1, apart=0.9)] if self.there else []

    def name(self, before, after, rules):
        return Named("bag", "new", 0.9)


def with_thing():
    p = scene()
    p[64:128, 96:160] = scene(9)[64:128, 96:160]
    return p


class NoSource:
    def __init__(self, _config):
        raise ConnectionError("no camera in this test")


@pytest.fixture
def keeper(tmp_path):
    pytest.importorskip("cv2")
    k = Cameras(tmp_path / "cameras", RULES, FakeEyes(), NoSource)
    yield k
    k.stop()


@pytest.fixture
def watch(keeper):
    return cameras.Watch("shared", config(), keeper, NoSource)


def show(watch, picture, times=1, frames=None):
    for n in range(times):
        watch.take(judge(frames or film(picture, seed=n), watch.known, watch.keeper.eyes, RULE))


def files(keeper):
    return sorted(p.name for p in keeper.folder.glob("*.jpg"))


def test_a_change_must_last_and_then_two_small_pictures_are_kept(watch, keeper):
    show(watch, scene())
    assert files(keeper) == ["view-1.jpg"]
    show(watch, with_thing(), RULE.lasts - 1)
    show(watch, scene())
    show(watch, with_thing(), RULE.lasts - 1)
    assert keeper.changes("shared", "corridor") == []                                 # never long enough
    show(watch, with_thing())
    (c,) = keeper.changes("shared", "corridor")
    assert c["state"] == "open" and files(keeper) == ["change-1-after.jpg", "change-1-before.jpg", "view-1.jpg"]
    assert keeper.words(c) == "Something new is there: the picture model takes it for a bag or suitcase. Seen in a picture, not measured."
    show(watch, scene(), RULE.lasts)
    assert keeper.changes("shared", "corridor")[0]["state"] == "gone"


def test_while_somebody_may_be_there_nothing_is_kept_and_nothing_concluded(watch, keeper):
    keeper.eyes.there = True
    show(watch, scene(), 3)
    assert files(keeper) == [] and watch.known == [] and watch.somebody_since
    keeper.eyes.there = False
    show(watch, scene())
    keeper.eyes.there = True
    show(watch, with_thing(), 5)
    assert files(keeper) == ["view-1.jpg"] and keeper.changes("shared", "corridor") == []
    with pytest.raises(NotNow):
        watch.normal_now()
    assert judge(film(scene()), watch.known, keeper.eyes, RULE).picture is None       # not even handed on


def test_a_restless_view_counts_as_somebody_also_when_the_network_sees_nobody(watch, keeper):
    frames = film(scene())
    for n, f in enumerate(frames):
        f[60:140, 100 + 8 * (n % 3):150 + 8 * (n % 3)] = 30
    show(watch, None, 2, frames)
    assert watch.somebody_since and files(keeper) == []


def test_a_person_can_say_that_it_is_normal_now(watch, keeper):
    show(watch, scene())
    show(watch, with_thing(), RULE.lasts)
    watch.normal_now()
    assert keeper.changes("shared", "corridor")[0]["state"] == "normal" and len(watch.known) == 1
    show(watch, with_thing(), RULE.lasts + 1)
    assert [c["state"] for c in keeper.changes("shared", "corridor")] == ["normal"]
    show(watch, scene(), RULE.lasts)                                                  # and now its absence is a change
    assert keeper.changes("shared", "corridor")[0]["state"] == "open"


def test_a_blind_camera_is_reported_after_a_while_and_the_dark_is_not(watch):
    show(watch, scene())
    show(watch, np.full((HIGH, WIDE, 3), 120, np.uint8), RULE.blind_lasts - 1)
    assert not watch.blind
    show(watch, np.full((HIGH, WIDE, 3), 120, np.uint8))
    assert watch.blind and watch.sight == "covered"
    show(watch, np.full((HIGH, WIDE, 3), 3, np.uint8), 10)
    assert watch.sight == "dark" and not watch.blind
    for _ in range(3):
        watch.take(Round("silent"))
    assert watch.blind


def test_what_was_open_is_still_open_after_a_restart(watch, keeper):
    show(watch, scene())
    show(watch, with_thing(), RULE.lasts)
    after = cameras.Watch("shared", config(), keeper, NoSource)
    show(after, with_thing(), RULE.lasts)
    assert len(keeper.changes("shared", "corridor")) == 1
    show(after, scene(), RULE.lasts)
    assert keeper.changes("shared", "corridor")[0]["state"] == "gone"


def test_the_pictures_of_a_change_are_deleted_after_their_time(watch, keeper, monkeypatch):
    show(watch, scene())
    show(watch, with_thing(), RULE.lasts)
    keeper.keep({})
    assert len(files(keeper)) == 3
    monkeypatch.setattr(cameras, "utc_now", lambda: "2099-01-01T00:00:00.000+00:00")
    keeper.keep({})
    assert files(keeper) == ["view-1.jpg"] and keeper.changes("shared", "corridor")[0]["before"] is None


# ------------------------------------------------------------------ in the app

@pytest.fixture
def shared(policy, keeper, tmp_path):
    inv, clock = load_inventory(CONFIG / "inventory.camera-shared.yaml", policy.lexicon), FakeClock()
    building_config = BuildingConfig.model_validate({"name": "Test", "homes": {
        "flat-101": {"label": "Flat 101", "inventory": "inventory.sim-studio.yaml"}, "shared": {"label": "Shared rooms", "inventory": "inventory.camera-shared.yaml"}}})
    db = History(home_db("shared", tmp_path), inv, clock)
    building = create_building(building_config, policy, [], tmp_path, clock, cameras=keeper)
    yield building, db
    db.store.close()
    building.close()


AT = "/api/building/cameras/shared/corridor"


def client(building, demo=False):
    c = TestClient(create_app(building, building.homes["shared"].service.policy, passcode=CODE, demo=demo))
    assert c.post("/api/session", json={"passcode": CODE}).status_code == 200
    return c


def test_it_is_off_until_staff_turn_it_on_and_tenants_are_told(shared, keeper):
    building, _ = shared
    c = client(building)
    keeper.keep({h.home_id: h.service for h in building.homes.values()})
    (row,) = c.get("/api/building/cameras").json()["cameras"]
    assert row["on"] is False and row["recording"] and keeper.watches == {}
    assert c.post(f"{AT}/normal").status_code == 409
    assert c.put(AT, json={"on": True}).status_code == 200
    assert ("shared", "corridor") in keeper.watches
    assert c.post(f"{AT}/normal").status_code == 409                 # no clear picture yet: a reason, not a server error
    assert cameras.notice(building, keeper) == [{"where": "Corridor", "on": True, "recording": True}]
    assert c.put(AT, json={"on": False}).status_code == 200
    assert keeper.watches == {}
    assert c.put("/api/building/cameras/flat-101/corridor", json={"on": True}).status_code == 404


def test_nobody_without_the_passcode_sees_a_picture_and_the_open_demo_changes_nothing(shared):
    building, _ = shared
    stranger = TestClient(create_app(building, building.homes["shared"].service.policy, passcode=CODE))
    for path in ("/api/building/cameras", f"{AT}/view.jpg", f"{AT}/before.jpg?change=1"):
        assert stranger.get(path).status_code == 401
    assert stranger.put(AT, json={"on": True}).status_code == 401
    open_demo = client(building, demo=True)
    assert open_demo.put(AT, json={"on": True}).status_code == 403 and open_demo.post(f"{AT}/normal").status_code == 403


def test_a_change_becomes_a_work_order_with_a_cause_and_ends_when_the_place_is_clear(shared, keeper):
    building, db = shared
    c, caretaker = client(building), Caretaker(building)
    c.put(AT, json={"on": True})
    w = keeper.watches["shared", "corridor"]
    show(w, scene())
    show(w, with_thing(), RULE.lasts)
    db.add("corridor.temp", 20.0)
    (fault,) = [f for f in engineer.faults(building.homes["shared"]) if f["kind"] == cameras.CHANGED]
    assert fault["where"] == "Corridor camera" and fault["level"] == 3 and "plays a recording" in fault["detail"]
    caretaker.look()
    caretaker.look()
    order = next(o for h in caretaker.page()["homes"] for o in h["orders"] if o["kind"] == cameras.CHANGED)
    assert {"view_recorded", "looks_new", "one_place"} <= {f["sign"] for f in order["found"]["findings"]} and order["found"]["causes"][0]["cause"] == "left"
    assert c.get(f"{AT}/after.jpg?change=1").headers["content-type"] == "image/jpeg"
    # That bag goes, and at once something else is there: a new order, not the old findings about the new thing.
    other = scene()
    other[128:176, 176:240] = scene(9)[128:176, 176:240]
    show(w, other, RULE.lasts)
    for _ in range(3):
        caretaker.look()
    orders = [o for h in caretaker.page()["homes"] for o in h["orders"] if o["kind"] == cameras.CHANGED]
    assert sorted(o["state"] for o in orders) == ["gone", "proposed"]
    show(w, scene(), RULE.lasts)
    caretaker.look()
    assert {o["state"] for h in caretaker.page()["homes"] for o in h["orders"] if o["kind"] == cameras.CHANGED} == {"gone"}
    assert next(o for h in caretaker.page()["homes"] for o in h["orders"] if o["kind"] == cameras.CHANGED)["state"] == "gone"


def test_every_way_to_be_blind_has_words_and_a_cause(shared, keeper, policy):
    building, db = shared
    keeper.turn("shared", cameras.cameras_of(building.homes["shared"].service)[0], True)
    w = keeper.watches["shared", "corridor"]
    while w.sight is None:                  # its own thread reports once that nothing answers
        time.sleep(0.01)
    db.add("corridor.temp", 20.0)
    wanted = {"covered": "covered", "blurred": "dirty", "other_view": "moved", "frozen": "hangs", "silent": "no_power"}
    from copilot.api.investigate import Case, investigate
    for sight, cause in wanted.items():
        for _ in range(RULE.blind_lasts):
            w.take(Round(sight))
        (fault,) = [f for f in engineer.faults(building.homes["shared"]) if f["kind"] == cameras.BLIND]
        from datetime import datetime, timezone
        found = investigate(Case(building, building.homes["shared"], fault, {}, [], 1, datetime.now(timezone.utc)))
        assert found.causes[0].cause == cause and found.verdict == "likely"


def test_a_recording_plays_by_its_list_and_is_never_frozen(monkeypatch):
    pytest.importorskip("cv2")
    monkeypatch.chdir(CONFIG.parent)
    source = open_source(config(source="recording:config/recordings/corridor"))
    frames = [source.picture(0, threading.Event()) for _ in range(3)]
    assert not look.frozen(frames)
    source._began -= 300                                   # the backpack is there by now
    assert np.abs(source.picture(0, threading.Event()).astype(int) - frames[0]).mean() > 5


def test_a_stream_reports_a_camera_that_is_not_there():
    pytest.importorskip("cv2")
    began = time.monotonic()
    with pytest.raises(ConnectionError):
        Stream(config(source="rtsp://127.0.0.1:9/none"))
    assert time.monotonic() - began < 20


def test_the_rules_in_the_file_are_complete():
    assert ViewRule.model_validate(RULE.model_dump()) == RULE and RULES.things["other"].classes == []
    assert not any(0 in t.classes for t in RULES.things.values())                     # 0 is a person
