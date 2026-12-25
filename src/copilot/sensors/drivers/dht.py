"""DHT11 or DHT22, read through the driver built into the Pi's kernel.

bus: {type: gpio, pin: 4}        the GPIO number of the data wire, not the position on the header
options: {path: ...}             only if the kernel lists the sensor somewhere unusual

Turn the kernel driver on once, in /boot/firmware/config.txt, then restart the Pi:

    dtoverlay=dht11,gpiopin=4

The kernel does the timing and checks the checksum. Python is too slow for that, and misses many
readings. A reading that fails is reported as failed. It is never replaced by the one before.

The kernel keeps a reading for 2 seconds, so an interval below that only repeats values.
"""

from __future__ import annotations

from pathlib import Path

from copilot.contracts import DeviceConfig, RawReading

from ..base import BaseDriver

ROOT = Path("/sys/bus/iio/devices")
FILES = {"air_temperature": "in_temp_input", "relative_humidity": "in_humidityrelative_input"}


def decode(text: str) -> float:
    """The kernel writes thousandths: 31700 is 31.7."""
    return int(text) / 1000


def find(root: Path, pin: int) -> Path:
    """The kernel names the sensor after its pin, in hexadecimal: pin 17 is dht11@11."""
    names = {p: (p / "name").read_text(encoding="utf-8").strip() for p in sorted(root.glob("iio:device*"))}
    dht = {p: n for p, n in names.items() if n.startswith("dht11")}
    for p, n in dht.items():
        if n == f"dht11@{pin:x}":
            return p
    if dht:
        raise OSError(f"the kernel has {', '.join(dht.values())}, but the inventory says pin {pin}")
    raise OSError(f"the kernel has no DHT sensor. Add dtoverlay=dht11,gpiopin={pin} to "
                  "/boot/firmware/config.txt and restart the Pi")


class Driver(BaseDriver):
    def __init__(self, config: DeviceConfig):
        super().__init__(config)
        self._pin = int(config.bus["pin"])
        unknown = [c.measurand for c in config.channels if c.measurand not in FILES]
        if unknown:
            raise ValueError(f"{config.device_id}: a DHT sensor cannot measure {', '.join(unknown)}")
        self._folder: Path | None = None

    def open(self) -> None:
        path = self.config.options.get("path")
        self._folder = Path(path) if path else find(ROOT, self._pin)

    def read(self) -> list[RawReading]:
        out, failed = [], None
        for c in self.config.channels:
            # Both values come in one message, so when it fails both are missing.
            if failed is None:
                try:
                    text = (self._folder / FILES[c.measurand]).read_text(encoding="ascii").strip()
                    out.append(RawReading(channel_id=c.channel_id, value=decode(text), raw=int(text)))
                    continue
                except (OSError, ValueError) as e:
                    failed = f"no valid message from the sensor ({getattr(e, 'strerror', None) or e})"
            out.append(RawReading(channel_id=c.channel_id, value=None, error=failed))
        return out
