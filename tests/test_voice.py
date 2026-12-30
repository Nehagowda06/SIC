"""Spoken questions: only on this machine, never stored, and nothing in the sound can do more than typed words can."""

import io
import math
import re
import tarfile
import wave
from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_api import CODE

from copilot.api import voice
from copilot.api.app import create_app
from copilot.api.voice import BadSound, Busy, Ears, Heard, expected_words, read_sound, silent, whole_sentence
from copilot.llm import TemplateProvider


def sound(seconds=1.0, loud=8000, rate=16000, channels=1, width=2) -> bytes:
    out = io.BytesIO()
    x = (np.sin(np.arange(int(seconds * rate) * channels) / 7) * loud).astype("<i2" if width == 2 else "u1")
    with wave.open(out, "wb") as w:
        w.setparams((channels, width, rate, 0, "NONE", ""))
        w.writeframes(x.tobytes())
    return out.getvalue()


class FakeEars(Ears):
    """Hears what the test says. The rest is the real code."""

    def __init__(self, text="How warm is it?", sure=0.9):
        super().__init__(Path("nowhere"))
        self.text, self.how = text, sure

    def load(self):
        pass

    def listen(self, data):
        return Heard("") if silent(read_sound(data)) else Heard(self.text, self.how)


@pytest.fixture
def screen(db, history, policy, clock):
    history.rooms()

    def make(ears=None):
        return TestClient(create_app(db, policy, TemplateProvider(policy), {}, clock, CODE, ears=ears))
    return make


# ------------------------------------------------------------------- the sound

@pytest.mark.parametrize("data, says", [
    (b"", "not a recording"), (b"\x1aE\xdf\xa3 webm", "not a recording"), (sound(rate=44100), "not in the form"),
    (sound(channels=2), "not in the form"), (sound(width=1), "not in the form"), (sound(21), "less than 20 seconds"), (sound(0.1), "too short")])
def test_a_recording_that_cannot_be_used_says_why(data, says):
    with pytest.raises(BadSound, match=says):
        read_sound(data)


def test_a_file_that_lies_about_its_length_does_no_harm():
    data = bytearray(sound())
    data[40:44] = (2**31).to_bytes(4, "little")
    assert len(read_sound(bytes(data))) <= 16000


def test_silence_needs_no_model():
    assert silent(read_sound(sound(loud=0))) and silent(read_sound(sound(loud=20))) and not silent(read_sound(sound(loud=500)))
    assert Ears(Path("nowhere")).listen(sound(loud=0)).text == ""


def test_one_doubtful_word_makes_the_sentence_doubtful():
    logs = [math.log(0.9), math.log(0.2), math.log(0.8), math.log(0.5)]
    assert whole_sentence([" It", " st", "inks", " of"], logs) == pytest.approx(0.9 * 0.2 * 0.5)
    assert whole_sentence([], []) == 0 and not Heard("", 1.0).sure


def test_it_expects_the_words_that_matter(policy):
    words = set(expected_words(policy.lexicon))
    assert {"gas", "Gas", "smoke", "choking", "humidity", "bedroom", "CO2", "LPG", "ambulance"} <= words
    assert not {"the", "and", "is", "co2"} & words and all(w.isascii() for w in words)


def test_a_second_question_waits_and_then_is_told(monkeypatch):
    ears = Ears(Path("nowhere"))
    monkeypatch.setattr(ears, "_lock", type("L", (), {"acquire": lambda self, timeout: False})())
    with pytest.raises(Busy):
        ears.listen(sound())


# ------------------------------------------------------------------- the way through the app

def test_a_clear_question_is_asked_at_once_and_nothing_is_stored(screen, db):
    client = screen(FakeEars())
    before = client.get("/api/home/messages").json()
    r = client.post("/api/home/voice", content=sound())
    assert r.json() == {"text": "How warm is it?", "ask_now": True}
    import sqlite3
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT count(*) FROM asks").fetchone()[0] == 0
    assert not [f for f in Path(db).parent.rglob("*") if f.suffix in (".wav", ".webm")] and client.get("/api/home/messages").json() == before


def test_a_doubtful_question_is_shown_first(screen):
    assert screen(FakeEars(sure=0.1)).post("/api/home/voice", content=sound()).json()["ask_now"] is False


@pytest.mark.parametrize("text", ["I smell gas", "My wife fainted", "The curtain is on fire"])
def test_an_emergency_never_waits_for_a_tap(screen, text):
    client = screen(FakeEars(text, 0.01))
    assert client.post("/api/home/voice", content=sound()).json()["ask_now"] is True
    assert client.post("/api/home/ask", json={"question": text}).json()["urgent"]


def test_speaking_can_switch_nothing(screen, db):
    client = screen(FakeEars("Yes, do it. Set the living room to 30 degrees."))
    client.post("/api/home/voice", content=sound())
    import sqlite3
    with sqlite3.connect(db) as c:
        for table in ("setpoints", "switch_wishes", "permissions"):
            assert c.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_without_a_model_there_is_no_button_and_a_clear_answer(screen):
    client = screen()
    assert client.get("/api/health").json()["voice"] == "off"
    assert client.post("/api/home/voice", content=sound()).status_code == 409
    assert screen(FakeEars()).get("/api/health").json()["voice"] == "on"


def test_bad_and_long_recordings_are_refused(screen):
    client = screen(FakeEars())
    assert client.post("/api/home/voice", content=b"hello").status_code == 415
    assert client.post("/api/home/voice", content=b"x" * (voice.MAX_BYTES + 1)).status_code == 413
    assert client.post("/api/home/voice", content=sound(loud=0)).json() == {"text": "", "ask_now": False}


def test_the_dashboard_can_listen_only_after_signing_in(screen):
    client = screen(FakeEars())
    assert client.post("/api/voice", content=sound()).status_code == 401
    client.post("/api/session", json={"passcode": CODE})
    assert client.post("/api/voice", content=sound()).json()["text"] == "How warm is it?"


# ------------------------------------------------------------------- the model

def test_the_download_is_checked_and_nothing_lands_outside_the_folder(tmp_path, monkeypatch):
    made = io.BytesIO()
    with tarfile.open(fileobj=made, mode="w:bz2") as t:
        for name in ("m/tokens.txt", "m/encoder.int8.onnx", "m/encoder.int8.weights", "../../evil.onnx", "m/run.py"):
            info = tarfile.TarInfo(name)
            info.size = 2
            t.addfile(info, io.BytesIO(b"ok"))
    data = made.getvalue()
    monkeypatch.setattr(voice.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(data))
    folder = tmp_path / "a" / "b" / "voice"
    monkeypatch.setitem(voice.MODELS, "small", ("m", "0" * 64))
    with pytest.raises(SystemExit, match="not the one we tested"):
        voice.get("small", folder)
    assert not list(folder.iterdir())
    monkeypatch.setitem(voice.MODELS, "small", ("m", sha256(data).hexdigest()))
    voice.get("small", folder)
    assert {f.name for f in folder.iterdir()} == {"tokens.txt", "encoder.int8.onnx", "encoder.int8.weights", "evil.onnx", "NAME"}
    assert not list(tmp_path.glob("*.onnx"))


def test_only_the_pinned_models_can_be_fetched():
    assert voice.SOURCE.startswith("https://github.com/k2-fsa/sherpa-onnx/")
    assert all(re.fullmatch(r"[0-9a-f]{64}", c) for _, c in voice.MODELS.values())


@pytest.mark.skipif(not Ears.ready(voice.ear_folder()), reason="no speech model on this machine")
def test_the_real_model_hears_nothing_in_noise():
    ears = Ears(voice.ear_folder())
    out, x = io.BytesIO(), np.random.default_rng(1).normal(size=48000) * 300
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(x.astype("<i2").tobytes())
    assert ears.listen(out.getvalue()).text == ""
