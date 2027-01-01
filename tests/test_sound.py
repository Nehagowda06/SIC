"""Microphones beside machines: what counts as another sound, what is never kept, and who may do what. No real microphone is used."""

import threading
import time
from datetime import datetime, timezone

import numpy as np
import pytest
from conftest import CONFIG, FakeClock, History
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_engineer import CODE

from copilot.api import engineer, sounds
from copilot.api.app import create_app, create_building
from copilot.api.cameras import NotNow
from copilot.api.investigate import Case, investigate
from copilot.api.sounds import Listener, Sounds, open_source
from copilot.api.work import Caretaker
from copilot.contracts import BuildingConfig
from copilot.contracts.sound import MicrophoneConfig, SoundChange
from copilot.policy import load_inventory, load_sounds
from copilot.quality import sound as ear
from copilot.store import home_db

RULE = load_sounds(CONFIG)
SHORT = RULE.model_copy(update={"known": 60, "together": 6})      # the same rules, with less to do
RATE = 16000


def config(**more):
    return MicrophoneConfig(**({"microphone_id": "exhaust-fan", "zone_id": "plant", "label": "exhaust fan", "shared": True, "people_told": True,
                                "source": "recording:nowhere", "note": "made for a test"} | more))


# ------------------------------------------------------------------ pure functions

def hum(seed, loud=0.02, tone=0.0, hz=1200, seconds=3, rate=RATE):
    """A machine: noise that falls with the tone, and if wanted one clear tone."""
    r, n = np.random.default_rng(seed), int(seconds * rate)
    f = np.fft.rfft(r.normal(size=n))
    f /= np.sqrt(1 + np.fft.rfftfreq(n, 1 / rate) / 200)
    x = np.fft.irfft(f, n)
    return loud * x / x.std() * 10 ** (r.normal(0, 0.5) / 20) + tone * np.sin(2 * np.pi * hz * np.arange(n) / rate)


def made(n, start=0, **more):
    return np.stack([ear.sketch(hum(start + i, **more), RATE) for i in range(n)])


@pytest.fixture(scope="module")
def known():
    return made(60)


@pytest.fixture(scope="module")
def usual(known):
    return ear.learn(known, SHORT)


def test_the_same_machine_sounds_as_usual(usual):
    assert all(ear.compare(made(6, 1000 + 10 * i), usual, SHORT).times < 1 for i in range(5))


def test_a_new_tone_and_a_louder_machine_are_noticed_and_described(usual):
    c = ear.compare(made(6, 500, tone=0.01), usual, SHORT)
    assert c.times > 1 and 1100 < c.tone_hz < 1300
    c = ear.compare(made(6, 500, loud=0.04), usual, SHORT)
    assert c.times > 1 and 5 < c.louder_db < 7 and c.tone_hz is None
    c = ear.compare(made(6, 500, loud=0.002), usual, SHORT)
    assert c.louder_db < -RULE.stopped


def test_a_short_noise_or_a_voice_hardly_counts():
    x = hum(1, seconds=10)
    bang = x.copy()
    bang[RATE:3 * RATE] += np.random.default_rng(2).normal(0, 0.5, 2 * RATE)          # very loud, for two of ten seconds
    assert np.abs(ear.sketch(bang, RATE) - ear.sketch(x, RATE)).max() < 1.5
    assert np.abs(ear.sketch(x + 0.1 * np.random.default_rng(2).normal(size=len(x)), RATE) - ear.sketch(x, RATE)).max() > 10


def test_the_levels_do_not_depend_on_how_many_values_a_second_the_microphone_takes():
    t = lambda rate: 0.1 * np.sin(2 * np.pi * 997 * np.arange(3 * rate) / rate)
    a, b = ear.sketch(t(16000), 16000), ear.sketch(t(48000), 48000)
    assert np.argmax(a) == np.argmax(b) and abs(a.max() - b.max()) < 1
    with pytest.raises(ValueError):
        ear.sketch(t(8000), 8000)


def test_what_a_microphone_that_hears_nothing_sounds_like():
    assert ear.hearing(hum(1)) == "fine"
    assert ear.hearing(np.zeros(RATE)) == ear.hearing(np.zeros(0)) == "nothing"
    assert ear.hearing(np.clip(hum(1, loud=2), -1, 1)) == "too_loud"


def test_a_machine_that_starts_and_stops_is_told_from_one_that_only_varies(known):
    both = np.r_[made(30), made(30, 100, loud=0.002)]
    at = ear.runs_above(both, RULE)
    assert at and (ear.level(both) > at).tolist() == [True] * 30 + [False] * 30
    assert ear.runs_above(known, RULE) is None


# ------------------------------------------------------------------ what is allowed

@pytest.mark.parametrize("wrong", [{"shared": False}, {"people_told": False}, {"note": None}, {"source": "http://10.0.0.5/a"}, {"source": "mic:0", "every_s": 5},
                                   {"microphone_id": "../x"}])
def test_an_entry_that_breaks_a_rule_is_refused(wrong):
    with pytest.raises(ValidationError):
        config(**wrong)


def test_nothing_here_can_store_or_send_a_sound():
    source = (CONFIG.parent / "src/copilot/api/sounds.py").read_text(encoding="utf-8")
    assert not any(w in source for w in ('"wb"', "writeframes", "write_bytes", ".save(", "tofile", "urllib", "socket", "FileResponse"))
    assert source.count(".tobytes()") == 1            # the 64 levels


def test_a_real_microphone_is_opened_for_one_recording_and_closed(monkeypatch):
    import sys
    import types
    log = []

    class Stream:
        def __init__(self, **how):
            log.append(how)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            log.append("closed")

        def read(self, n):
            return np.full((n, 1), 0.1, np.float32), False

    fake = types.SimpleNamespace(InputStream=Stream, PortAudioError=type("PortAudioError", (Exception,), {}))
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    x, rate = open_source(config(source="mic:2", every_s=600)).listen(3, threading.Event())
    assert rate == 48000 and len(x) == 3 * rate and log == [{"samplerate": 48000, "channels": 1, "dtype": "float32", "device": 2}, "closed"]

    def broken(**_):
        raise fake.PortAudioError("no such device")
    fake.InputStream = broken
    with pytest.raises(ConnectionError):
        open_source(config(source="mic:2", every_s=600)).listen(3, threading.Event())


# ------------------------------------------------------------------ one microphone, with stand-ins

class NoSource:
    def __init__(self, _config):
        raise ConnectionError("no microphone in this test")


@pytest.fixture
def keeper(tmp_path):
    k = Sounds(tmp_path / "sounds", SHORT, NoSource)
    yield k
    k.stop()


@pytest.fixture
def listener(keeper):
    return Listener("shared", config(), keeper, NoSource)


def hear(x, many):
    for s in many:
        x.take("fine", s)


def states(keeper):
    return [c["state"] for c in keeper.changes("shared", "exhaust-fan")]


def test_it_learns_first_and_then_a_change_is_opened_and_closed(listener, keeper, known):
    hear(listener, known[:59])
    assert listener.usual is None and listener.learned == 59
    hear(listener, known[59:])
    assert listener.usual is not None
    hear(listener, made(12, 300))
    assert states(keeper) == []
    hear(listener, made(6, 400, tone=0.02))
    (c,) = keeper.changes("shared", "exhaust-fan")
    assert c["state"] == "open" and "Hz stands out" in sounds.words(c["found"], SHORT)
    hear(listener, made(6, 500))
    assert states(keeper) == ["gone"]


def test_what_it_knows_and_what_was_open_survives_a_restart(listener, keeper, known):
    hear(listener, known)
    hear(listener, made(6, 400, tone=0.02))
    after = Listener("shared", config(), keeper, NoSource)
    assert after.usual.limit == pytest.approx(listener.usual.limit, rel=1e-4) and len(after.newest) == 6
    hear(after, made(1, 450, tone=0.02))
    assert states(keeper) == ["open"]
    hear(after, made(6, 500))
    assert states(keeper) == ["gone"]


def test_a_person_can_say_that_it_is_normal_now(listener, keeper, known):
    with pytest.raises(NotNow):
        listener.normal_now()
    hear(listener, known)
    hear(listener, made(6, 400, tone=0.02))
    listener.normal_now()
    assert states(keeper) == ["normal"] and listener.usual is None and listener.learned == 6
    hear(listener, made(54, 600, tone=0.02))
    hear(listener, made(6, 800, tone=0.02))
    assert states(keeper) == ["normal"]
    hear(listener, made(6, 900))                       # and now the old sound is the other one
    assert states(keeper) == ["open", "normal"]


def test_a_machine_that_stands_still_now_and_then_is_only_judged_while_it_runs(listener, keeper):
    for i in range(30):
        hear(listener, made(2, 10 * i))
        hear(listener, made(1, 10 * i + 5, loud=0.002))
    assert listener.usual is not None and listener.runs_above is not None
    hear(listener, made(10, 700, loud=0.002))
    assert states(keeper) == [] and listener.stands_since and listener.newest == []
    hear(listener, made(6, 800, tone=0.02))
    assert states(keeper) == ["open"] and listener.stands_since is None


def test_a_deaf_microphone_is_reported_after_a_while(listener):
    for _ in range(RULE.deaf_lasts - 1):
        listener.take("nothing")
    assert not listener.deaf
    listener.take("nothing")
    assert listener.deaf
    listener.take("fine", made(1)[0])
    assert not listener.deaf


def test_only_levels_are_stored_and_no_more_than_needed(listener, keeper, known):
    hear(listener, known)
    hear(listener, made(10, 300))
    with keeper._db() as db:
        rows = db.execute("SELECT kind, COUNT(*) AS n, MAX(LENGTH(levels)) AS size FROM sketches GROUP BY kind ORDER BY kind").fetchall()
    assert [tuple(r) for r in rows] == [("known", 60, 64 * 4), ("new", 6, 64 * 4)]
    assert sorted(p.name for p in keeper.folder.iterdir()) == ["sounds.db"]


def test_every_description_is_a_full_sentence():
    change = lambda **x: SoundChange(**({"times": 2, "louder_db": 0, "where": "low", "where_db": 0} | x))
    assert sounds.words(change(), RULE) == "The mix of its tones is different than usual."
    assert sounds.words(change(louder_db=-14, where_db=-15), RULE) == "It is so much quieter that it may stand still."
    assert sounds.words(change(louder_db=4, where="high", where_db=6, tone_hz=1234), RULE) == \
        "It is 4 dB louder than usual. The high tones got stronger most. A tone near 1200 Hz stands out more than before."


def test_the_recording_in_the_repository_is_learned_and_its_broken_fan_is_noticed(monkeypatch, tmp_path):
    monkeypatch.chdir(CONFIG.parent)
    keeper, source = Sounds(tmp_path / "s", RULE, NoSource), open_source(config(source="recording:config/recordings/fan"))
    source._rng, x = np.random.default_rng(1), Listener("shared", config(), keeper, NoSource)

    def play(n):
        for _ in range(n):
            s, rate = source.listen(RULE.listen_s, threading.Event())
            x.take(ear.hearing(s), ear.sketch(s, rate))
    play(300)
    assert x.usual is not None and states(keeper) == []
    play(RULE.together)
    assert states(keeper) == ["open"]


# ------------------------------------------------------------------ in the app

@pytest.fixture
def shared(policy, keeper, tmp_path):
    inv, clock = load_inventory(CONFIG / "inventory.sound-shared.yaml", policy.lexicon), FakeClock()
    building_config = BuildingConfig.model_validate({"name": "Test", "homes": {
        "flat-101": {"label": "Flat 101", "inventory": "inventory.sim-studio.yaml"}, "shared": {"label": "Shared rooms", "inventory": "inventory.sound-shared.yaml"}}})
    db = History(home_db("shared", tmp_path), inv, clock)
    building = create_building(building_config, policy, [], tmp_path, clock, sounds=keeper)
    yield building, db
    db.store.close()
    building.close()


AT = "/api/building/microphones/shared/exhaust-fan"


def client(building, demo=False):
    c = TestClient(create_app(building, building.homes["shared"].service.policy, passcode=CODE, demo=demo))
    assert c.post("/api/session", json={"passcode": CODE}).status_code == 200
    return c


def test_it_is_off_until_staff_turn_it_on_and_tenants_are_told(shared, keeper):
    building, _ = shared
    c = client(building)
    keeper.keep({h.home_id: h.service for h in building.homes.values()})
    (row,) = c.get("/api/building/microphones").json()["microphones"]
    assert row["on"] is False and row["recording"] and keeper.listeners == {}
    assert c.post(f"{AT}/again").status_code == 409
    assert c.put(AT, json={"on": True}).status_code == 200 and ("shared", "exhaust-fan") in keeper.listeners
    assert sounds.notice(building, keeper) == [{"where": "Plant room", "machine": "exhaust fan", "on": True, "recording": True}]
    assert c.post(f"{AT}/normal").status_code == 409
    assert c.put(AT, json={"on": False}).status_code == 200 and keeper.listeners == {}
    assert c.put("/api/building/microphones/flat-101/exhaust-fan", json={"on": True}).status_code == 404


def test_nobody_without_the_passcode_gets_in_and_the_open_demo_changes_nothing(shared):
    building, _ = shared
    stranger = TestClient(create_app(building, building.homes["shared"].service.policy, passcode=CODE))
    assert stranger.get("/api/building/microphones").status_code == stranger.put(AT, json={"on": True}).status_code == 401
    open_demo = client(building, demo=True)
    assert open_demo.put(AT, json={"on": True}).status_code == 403 and open_demo.post(f"{AT}/again").status_code == 403


def test_a_change_becomes_a_work_order_and_a_repair_counts_after_new_recordings(shared, keeper, known):
    building, db = shared
    c, caretaker = client(building), Caretaker(building)
    c.put(AT, json={"on": True})
    x = keeper.listeners["shared", "exhaust-fan"]
    hear(x, known)
    hear(x, made(6, 400, tone=0.02))
    db.add("plant.temp", 20.0)
    (fault,) = [f for f in engineer.faults(building.homes["shared"]) if f["kind"] == sounds.CHANGED]
    assert fault["where"] == "Plant room exhaust fan" and fault["level"] == 3 and "This is a recording" in fault["detail"]
    caretaker.look()
    caretaker.look()
    order = next(o for h in caretaker.page()["homes"] for o in h["orders"] if o["kind"] == sounds.CHANGED)
    assert {"sound_recorded", "sound_tone"} <= {f["sign"] for f in order["found"]["findings"]}
    assert order["found"]["verdict"] != "likely"                 # a sound does not say which part it is
    row = c.get("/api/building/microphones").json()["microphones"][0]
    assert row["ready"] and row["times"] > 1 and len(row["tones"]["now"]) == 64 and row["changes"][0]["state"] == "open"
    before = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    assert not sounds.looked_since(keeper, "shared", "exhaust-fan", before)
    hear(x, made(5, 500))
    assert not sounds.looked_since(keeper, "shared", "exhaust-fan", before)
    hear(x, made(1, 520))
    assert sounds.looked_since(keeper, "shared", "exhaust-fan", before)
    caretaker.look()
    assert next(o for h in caretaker.page()["homes"] for o in h["orders"] if o["kind"] == sounds.CHANGED)["state"] == "gone"


def found_cause(building, kind):
    (fault,) = [f for f in engineer.faults(building.homes["shared"]) if f["kind"] == kind]
    return investigate(Case(building, building.homes["shared"], fault, {}, [], 1, datetime.now(timezone.utc)))


def test_a_deaf_microphone_and_a_standing_machine_have_a_likely_cause(shared, keeper, known):
    building, db = shared
    keeper.turn("shared", sounds.microphones_of(building.homes["shared"].service)[0], True)
    x = keeper.listeners["shared", "exhaust-fan"]
    while x.hearing is None:                  # its own thread reports once that nothing answers
        time.sleep(0.01)
    db.add("plant.temp", 20.0)
    for heard, cause in {"nothing": "switched_off", "too_loud": "too_near", "gone": "unplugged"}.items():
        for _ in range(RULE.deaf_lasts):
            x.take(heard)
        found = found_cause(building, sounds.DEAF)
        assert found.causes[0].cause == cause and found.verdict == "likely"
    hear(x, known)
    hear(x, made(6, 400, loud=0.001))
    found = found_cause(building, sounds.CHANGED)
    assert found.causes[0].cause == "stands_still" and found.verdict == "likely"
