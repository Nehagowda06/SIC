"""Turns a spoken question into text, on this machine. No sound is stored, and none leaves it.

    python -m copilot.api.voice get [--small]     download the speech model once, into data/models/voice

The speech model only writes down what it heard. The text then goes the same way as a typed question.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import math
import os
import re
import ssl
import sys
import tarfile
import threading
import urllib.request
import wave
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path

import numpy as np

from copilot.contracts import Lexicon

RATE = 16000
LONGEST_S, SHORTEST_S = 20, 0.3
MAX_BYTES = RATE * 2 * LONGEST_S + 1000
QUIET = 0.002           # the loudest tenth of a second is below this: nobody spoke into the microphone
EXPECT = 1.5            # how much easier an expected word is. More, and it hears emergencies that nobody mentioned
PAD_S = 0.6             # silence around the recording: many people start to speak before the microphone does
SURE = 0.4              # below this the person sees the words first, and asks with a tap
SOURCE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
MODELS = {      # NVIDIA Parakeet, CC BY 4.0, made ready for sherpa-onnx. The second value is the checksum of the file
    "large": ("sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8", "32138e576b4f074155bb3c51f3a7c242c741948b5fce2c6e670cfbf43ccd4775"),
    "small": ("sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8", "f628312e9fdf8686374cb01a69425c41732529d540860311f16f37cbc32cfe9b"),
}


class BadSound(ValueError):
    """Says to the person why the recording cannot be used."""


class Busy(RuntimeError):
    """Another question is being listened to."""


@dataclass(frozen=True)
class Heard:
    text: str
    how_sure: float = 0.0       # what the model gives the whole sentence, 0 to 1. Longer ones get less. Not a measured chance

    @property
    def sure(self) -> bool:
        return bool(self.text) and self.how_sure >= SURE


SMALL_WORDS = frozenset("""the and are for has had was his her not can but out with from this that they them there here have been very feel feels
feeling like some something one all any get getting going need now please what when which who why how does did will would should could too much
many more most less than then into over under our your you she him its it's i'm i've let left come comes came off open turn set give keep make
want see seeing seen say said tell know look looks just only own way day days time good bad well back down up half per rest old new last next
first left right big small full part parts side end kind lot lots thing things people person place name number level value""".split())


def expected_words(lexicon: Lexicon) -> list[str]:
    """The words of a home and of an emergency, from the same lists that a question is understood with. Hearing them is
    made a little easier: with a fan running, "gas" was heard as "dust"."""
    lists = [t for r in lexicon.occupant_reports.values() for t in (*r.terms, *(w for groups in r.together for g in groups for w in g))]
    lists += [t for q in lexicon.quantities.values() for t in (*q.terms, *q.exact_terms, *q.hints)]
    lists += [t for kind in lexicon.rooms for t in kind]
    found = {w for t in lists if t.isascii() for w in re.findall(r"[A-Za-z][A-Za-z0-9.']+", t)}
    found = {w for w in found if w.lower() not in SMALL_WORDS and (len(w) > 2 or w.isupper())}
    # Written as the model writes them: CO2 and LPG in capitals, and any word at the start of a sentence.
    return sorted({v for w in found for v in ((w.upper(),) if re.search(r"\d", w) or not re.search(r"[aeiouy]", w.lower()) else (w, w[0].upper() + w[1:]))})


def ear_folder() -> Path:
    return Path(os.environ.get("COPILOT_VOICE_MODEL") or "data/models/voice")


def read_sound(data: bytes) -> np.ndarray:
    """A WAV file with one channel, 16 bits and 16,000 values a second. The screens send exactly that."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, RATE):
                raise BadSound("This recording is not in the form that I can listen to.")
            x = np.frombuffer(w.readframes(RATE * LONGEST_S + 1), "<i2").astype(np.float32) / 32768
    except (wave.Error, EOFError, ValueError) as e:
        raise e if isinstance(e, BadSound) else BadSound("This is not a recording that I can listen to.") from None
    if len(x) > RATE * LONGEST_S:
        raise BadSound(f"Please ask in less than {LONGEST_S} seconds.")
    if len(x) < RATE * SHORTEST_S:
        raise BadSound("That was too short. Speak, then press again when you are done.")
    return x


def silent(x: np.ndarray) -> bool:
    step = RATE // 10
    whole = x[: len(x) // step * step].reshape(-1, step)
    return float(np.sqrt((whole**2).mean(1)).max()) < QUIET


class Ears:
    """One model for all homes. It listens to one recording at a time."""

    def __init__(self, folder: Path, words: list[str] = ()):
        self.folder, self.words, self._model, self._lock = folder, list(words), None, threading.Lock()
        self.name = next(iter((folder / "NAME").read_text(encoding="utf-8").split()), "unknown") if (folder / "NAME").exists() else "unknown"

    @staticmethod
    def ready(folder: Path) -> bool:
        return find_spec("sherpa_onnx") is not None and (folder / "tokens.txt").exists()

    def load(self) -> None:
        with self._lock:
            self._load()

    def _load(self):
        if self._model is None:
            import sherpa_onnx
            part = {n: str(next(self.folder.glob(f"{n}*.onnx"))) for n in ("encoder", "decoder", "joiner")}
            self._model = sherpa_onnx.OfflineRecognizer.from_transducer(
                **part, **self._expect(), tokens=str(self.folder / "tokens.txt"), num_threads=min(4, os.cpu_count() or 1), model_type="nemo_transducer")
        return self._model

    def _expect(self) -> dict:
        """The engine wants the words in one file, and the parts that words are made of in another."""
        if not self.words:
            return {}
        parts = [line.rsplit(" ", 1) for line in (self.folder / "tokens.txt").read_text(encoding="utf-8").splitlines()]
        vocab, words = self.folder / "bpe.vocab", self.folder / "words.txt"
        vocab.write_text("".join(f"{part}\t{-int(n)}\n" for part, n in parts if part != "<blk>"), encoding="utf-8")
        words.write_text("\n".join(self.words) + "\n", encoding="utf-8")
        return {"decoding_method": "modified_beam_search", "hotwords_file": str(words), "hotwords_score": EXPECT,
                "modeling_unit": "bpe", "bpe_vocab": str(vocab)}

    def listen(self, data: bytes) -> Heard:
        x = read_sound(data)
        if silent(x):
            return Heard("")
        if not self._lock.acquire(timeout=15):
            raise Busy("I am still listening to another question. Please try again in a moment.")
        try:
            model = self._load()
            stream = model.create_stream()
            rest = np.zeros(int(PAD_S * RATE), np.float32)
            stream.accept_waveform(RATE, np.concatenate([rest, x, rest]))
            model.decode_stream(stream)
            r = stream.result
        finally:
            self._lock.release()
        return Heard(" ".join(r.text.split())[:500], whole_sentence(r.tokens, r.ys_log_probs))


def whole_sentence(tokens: list[str], logs: list[float]) -> float:
    """Each word counts with its least sure part, and the words are multiplied."""
    words: list[float] = []
    for t, p in zip(tokens, logs, strict=False):
        if words and not t.startswith((" ", "▁")):
            words[-1] = min(words[-1], p)
        else:
            words.append(p)
    return math.exp(sum(words)) if words else 0.0


def get(size: str, folder: Path) -> None:
    """Downloads the model from its makers' page on GitHub, checks it, and unpacks only the files that are needed."""
    name, checksum = MODELS[size]
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / "download.tar.bz2"
    print(f"Downloading {name} ...", flush=True)
    digest = hashlib.sha256()
    import certifi      # Windows can hold an expired copy of a root certificate, and Python then refuses a good site
    trusted = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(f"{SOURCE}{name}.tar.bz2", timeout=60, context=trusted) as r, archive.open("wb") as f:
        while part := r.read(1 << 20):
            f.write(part)
            digest.update(part)
    if digest.hexdigest() != checksum:
        archive.unlink()
        raise SystemExit("The file is not the one we tested, so it was deleted. Try again later.")
    for old in (*folder.glob("*.onnx"), *folder.glob("*.weights")):
        old.unlink()
    with tarfile.open(archive) as t:
        for m in t:
            file = Path(m.name).name
            if m.isfile() and Path(file).suffix in (".onnx", ".weights", ".config", ".txt"):
                (folder / file).write_bytes(t.extractfile(m).read())
    archive.unlink()
    (folder / "NAME").write_text(name + "\n", encoding="utf-8")
    print(f"Ready in {folder}. Start the app again.")


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m copilot.api.voice")
    p.add_argument("do", choices=["get"])
    p.add_argument("--small", action="store_true", help="108 MB instead of 482 MB: faster, and hears less well")
    args = p.parse_args()
    if find_spec("sherpa_onnx") is None:
        sys.exit("Install the speech program first: pip install -e .[voice]")
    get("small" if args.small else "large", ear_folder())


if __name__ == "__main__":
    main()
