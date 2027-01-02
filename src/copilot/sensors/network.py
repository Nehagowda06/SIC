"""What the drivers for building networks (Modbus, BACnet) have in common.

- They can only read. Neither file holds the code of any command that writes, sets or restarts something.
- Only addresses inside the building are accepted, as numbers, so no name is ever looked up on the internet.
- No gas or smoke sensor may come this way: such a sensor is wired to the Pi, so its alert needs no network.
- A practice device runs on this machine and has a driver of its own, `practice_...`, so it can never pass for a real one.
"""

from __future__ import annotations

import errno
import ipaddress
import re
import time
from contextlib import contextmanager
from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from copilot.contracts import DeviceConfig, Origin, RawReading

from .base import BaseDriver


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PointFailed(Exception):
    """This one point has no usable value. The device itself answers, so the others are still read."""


def what_it_said(error: str) -> str | None:
    """Sorts a stored error of such a device: `fault` or `by_hand` as the device sees it, `setup` for what does not fit the inventory.
    None when nothing answered at all."""
    if re.match(r"\w+: |no answer within", error):          # the collector puts the kind of error before it
        return None
    if "by hand" in error or "out of service" in error:
        return "by_hand"
    return "fault" if re.search(r"reports a fault|has no value|could not read|busy|needs more time|too slow", error) else "setup"


@contextmanager
def plain_words():
    """The words of the operating system are for programmers, and stand on the page Faults."""
    try:
        yield
    except (ConnectionResetError, ConnectionRefusedError) as e:
        raise type(e)("nothing at this address accepts our questions") from None
    except TimeoutError:
        raise TimeoutError("the device does not answer") from None
    except OSError as e:
        if e.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, 10051, 10065):       # the last two are the numbers of Windows
            raise ConnectionError("there is no way to this address in the network") from None
        raise


def building_address(host: str, practice: bool) -> str:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError(f"{host!r} is not an address. Write the numbers, such as 192.168.1.50") from None
    if ip.version != 4 or ip.is_unspecified or ip.is_multicast or ip.is_reserved or not ip.is_private:
        raise ValueError(f"{host} is not an address inside a building (such as 192.168.1.50)")
    if practice != ip.is_loopback:
        raise ValueError(f"{host}: a practice device must run on this machine (127.0.0.1)" if practice else
                         f"{host} is this machine. For a practice device, use the driver that begins with practice_")
    return host


class NetworkDriver(BaseDriver):
    """Reads one device point by point. A subclass says how one point is read."""

    Point: ClassVar[type[Strict]]
    Bus: ClassVar[type[Strict]]

    def __init__(self, config: DeviceConfig, now=time.monotonic):
        super().__init__(config)
        self._now, self._again = now, False
        if [c for c in config.channels if c.hazard]:
            raise ValueError(f"{config.device_id}: a gas or smoke sensor must be wired to the Pi, not read over a network")
        left = set(config.options) - {"points"}
        points = config.options.get("points")
        ids = {c.channel_id for c in config.channels}
        if left or not isinstance(points, dict) or set(points) != ids:
            raise ValueError(f"{config.device_id}: options must hold `points` with one entry for each channel and nothing else")
        self.points = {cid: self.Point.model_validate(p) for cid, p in points.items()}
        self.bus = self.Bus.model_validate(config.bus)

    @property
    def practice(self) -> bool:
        return self.origin is not Origin.LIVE

    def point(self, channel, until: float) -> tuple[float, float | int]:
        """The value and the number as the device sent it. PointFailed if this one is unusable, OSError if nothing answers."""
        raise NotImplementedError

    def in_step(self, until: float) -> None:
        """For a protocol whose answers do not say which question they belong to: OSError if they may have been mixed up."""

    @property
    def numbered(self) -> bool:
        """Does each answer say which question it belongs to?"""
        return True

    def read(self) -> list[RawReading]:
        """What arrived before the connection broke is kept, if each answer can be matched to its question. If not, or if nothing arrived,
        the whole device failed, and the collector says so."""
        until, out, broken = self._now() + self.config.timeout_s, [], None
        if self._again:
            self.open()
            self._again = False
        for c in self.config.channels:
            if broken:
                out.append(RawReading(channel_id=c.channel_id, value=None, error=broken))
                continue
            try:
                if self._now() >= until:
                    raise PointFailed(f"the device was too slow: more than {self.config.timeout_s:g} s for all its points")
                with plain_words():
                    value, raw = self.point(c, until)
                out.append(RawReading(channel_id=c.channel_id, value=value, raw=raw))
            except PointFailed as e:
                out.append(RawReading(channel_id=c.channel_id, value=None, error=str(e)))
            except OSError as e:
                if not out or not self.numbered:
                    raise
                broken = f"{type(e).__name__}: {e}"
                out.append(RawReading(channel_id=c.channel_id, value=None, error=broken))
                self.close()                 # a late answer must never meet the next question
                self._again = True
        if not self.numbered:
            if self._now() >= until:
                raise TimeoutError(f"the device was too slow: more than {self.config.timeout_s:g} s for all its points")
            with plain_words():
                self.in_step(until)
        return out
