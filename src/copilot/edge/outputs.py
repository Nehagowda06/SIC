"""How an alert reaches a person without the api, the network or a browser.

An output that fails is logged and skipped. It must never stop the collector.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading

from copilot.contracts import Inventory, OutputConfig

log = logging.getLogger("copilot.alert")


class Output:
    def alarm(self, text: str) -> None:
        """Start, or keep, signalling."""

    def quiet(self) -> None:
        """Readings are quiet again. Stop any noise."""

    def close(self) -> None:
        self.quiet()


class Console(Output):
    def alarm(self, text: str) -> None:
        print(f"\n{'!' * 72}\nALERT: {text}\n{'!' * 72}\n", file=sys.stderr, flush=True)

    def quiet(self) -> None:
        print("Alert: readings are quiet again. This does not mean the room is safe.",
              file=sys.stderr, flush=True)

    def close(self) -> None:
        pass


class Beep(Output):
    """Sound through the computer's own speaker or HDMI."""

    def __init__(self):
        self._on = threading.Event()
        self._stop = threading.Event()
        threading.Thread(target=self._loop, name="beep", daemon=True).start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self._on.wait(timeout=0.5):
                try:
                    self._beep()
                except Exception:
                    log.exception("beep failed")
                    self._stop.wait(5)
                self._stop.wait(0.3)

    @staticmethod
    def _beep() -> None:
        if sys.platform == "win32":
            import winsound

            winsound.Beep(2000, 400)
        else:
            subprocess.run(["aplay", "-q", "-"], input=_tone(), check=True, timeout=5)

    def alarm(self, text: str) -> None:
        self._on.set()

    def quiet(self) -> None:
        self._on.clear()

    def close(self) -> None:
        self._on.clear()
        self._stop.set()


def _tone(hz: int = 2000, seconds: float = 0.4, rate: int = 16000) -> bytes:
    import io
    import wave

    half = max(1, rate // (2 * hz))
    frames = b"".join(
        (12000 if (i // half) % 2 else -12000).to_bytes(2, "little", signed=True)
        for i in range(int(rate * seconds)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


class Screen(Output):
    """A full-screen notice in its own process. A person can close it once readings are quiet."""

    def __init__(self):
        self._proc: subprocess.Popen | None = None

    def alarm(self, text: str) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                [sys.executable, "-m", "copilot.edge.notice"], stdin=subprocess.PIPE, text=True, encoding="utf-8")
        self._send(f"alarm {text}")

    def quiet(self) -> None:
        self._send("quiet")

    def _send(self, line: str) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.stdin.write(line + "\n")
            self._proc.stdin.flush()

    def close(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()


class GpioBuzzer(Output):
    def __init__(self, pin: int, active_high: bool = True):
        from gpiozero import Buzzer

        self._buzzer = Buzzer(pin, active_high=active_high)

    def alarm(self, text: str) -> None:
        self._buzzer.beep(on_time=0.4, off_time=0.2)

    def quiet(self) -> None:
        self._buzzer.off()

    def close(self) -> None:
        self._buzzer.off()
        self._buzzer.close()


def _build(cfg: OutputConfig) -> Output:
    if cfg.kind == "gpio_buzzer":
        return GpioBuzzer(cfg.pin, cfg.active_high)
    return {"console": Console, "beep": Beep, "screen": Screen}[cfg.kind]()


class Outputs:
    """Every configured output, driven together."""

    def __init__(self, outputs: list[Output]):
        self._outputs = outputs

    @classmethod
    def from_inventory(cls, inv: Inventory) -> Outputs:
        built: list[Output] = []
        for cfg in inv.outputs:
            try:
                built.append(_build(cfg))
            except Exception:
                log.exception("output %s could not start", cfg.kind)
        if not built:
            log.error("no configured output started; falling back to the console")
            built.append(Console())
        return cls(built)

    def _each(self, method: str, *args) -> None:
        for o in self._outputs:
            try:
                getattr(o, method)(*args)
            except Exception:
                log.exception("output %s failed", type(o).__name__)

    def alarm(self, text: str) -> None:
        self._each("alarm", text)

    def quiet(self) -> None:
        self._each("quiet")

    def close(self) -> None:
        self._each("close")
