"""Controllers of a building that speak BACnet/IP. Reading only.

bus: {host: 192.168.1.60}                        also `port` (47808)
bus: {host: 192.168.1.60, network: 5, station: 12}      a device on another BACnet network, behind the router at `host`
options:
  points:
    <channel_id>: {object: "analog-input,3"}     also `unit`, if the device names none

`python -m copilot.sensors.look bacnet 192.168.1.60` lists the points of a device.

- The device says its own unit. It must be the unit of the channel, or one that we can convert. Otherwise there is no reading.
- The device also says how it stands with a point. When it is at fault, set by hand or taken out of service, its number does not
  come from the sensor. Then there is no reading, and the reason is stored.

THE CODES IN `READ` ARE THE ONLY COMMANDS IN THIS FILE. Both read. Plain BACnet/IP has no passwords: anyone in its network can
command a controller, so we must never add a code that writes.
"""

from __future__ import annotations

import math
import re
import socket
import struct
import time
from dataclasses import dataclass
from typing import Any

from pydantic import Field, field_validator, model_validator

from ..network import NetworkDriver, PointFailed, Strict, building_address, plain_words

READ = {"property": 12, "properties": 14}

KINDS = {"analog-input": 0, "analog-output": 1, "analog-value": 2, "binary-input": 3, "binary-output": 4, "binary-value": 5,
         "device": 8, "multi-state-input": 13, "multi-state-output": 14, "multi-state-value": 19,
         "integer-value": 45, "large-analog-value": 46, "positive-integer-value": 48}
STATES = {3, 4, 5, 13, 14, 19}                   # these have no unit
PROPERTIES = {"object-list": 76, "object-name": 77, "present-value": 85, "reliability": 103, "status-flags": 111, "units": 117}
UNITS = {18: "Wh", 19: "kWh", 146: "MWh", 29: "pct", 98: "pct", 37: "lux", 53: "Pa", 54: "kPa", 133: "hPa", 62: "degC", 63: "K",
         64: "degF", 96: "ppm", 97: "ppb", 219: "ug_m3"}
NO_UNIT = 95
CONVERT = {("degF", "degC"): lambda v: (v - 32) / 1.8, ("K", "degC"): lambda v: v - 273.15, ("Wh", "kWh"): lambda v: v / 1000,
           ("MWh", "kWh"): lambda v: v * 1000, ("Pa", "hPa"): lambda v: v / 100, ("kPa", "hPa"): lambda v: v * 10}
UNRELIABLE = {1: "no sensor", 2: "above its range", 3: "below its range", 4: "open circuit", 5: "short circuit", 6: "no output",
              7: "not reliable", 8: "a process error", 9: "an impossible state", 10: "a wrong configuration",
              12: "no communication with the sensor"}
ERRORS = {31: "the device has no such object", 32: "the object has no such property", 27: "the device does not allow reading it"}
ANY_DEVICE = 4194303                             # "whichever device you are"
MAX_APDU = 1476


class Garbled(OSError):
    """An answer that cannot be read, or is not one to our question."""


class NotLikeThis(Exception):
    """The device cannot answer this form of the question. A simpler one may work."""


class BacnetError(PointFailed):
    def __init__(self, kind: int, code: int):
        super().__init__(ERRORS.get(code, f"the device refused (class {kind}, code {code})"))
        self.kind, self.code = kind, code


# ------------------------------------------------------------------------- the language of BACnet

@dataclass(frozen=True)
class ObjectId:
    kind: int
    number: int


@dataclass(frozen=True)
class Enum:
    value: int


@dataclass(frozen=True)
class Other:
    """A value that we do not use: its kind and its bytes."""

    tag: int
    data: bytes


@dataclass(frozen=True)
class Part:
    """A value inside a larger one."""

    tag: int
    inside: Any


@dataclass(frozen=True)
class _Tag:
    number: int
    context: bool
    kind: str          # data, open or close
    size: int          # for a yes or no without context: the value itself


class _Reader:
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, n: int) -> bytes:
        piece = self.data[self.at:self.at + n]
        if len(piece) != n:
            raise Garbled("the answer ends too soon")
        self.at += n
        return piece

    def number(self, n: int) -> int:
        return int.from_bytes(self.take(n), "big")

    @property
    def done(self) -> bool:
        return self.at >= len(self.data)

    def tag(self) -> _Tag:
        first = self.number(1)
        number, context, size = first >> 4, bool(first & 8), first & 7
        if number == 15:
            number = self.number(1)
        if context and size in (6, 7):
            return _Tag(number, True, "open" if size == 6 else "close", 0)
        if size == 5:
            size = self.number(1)
            if size == 254:
                size = self.number(2)
            elif size == 255:
                size = self.number(4)
        elif size > 5:
            raise Garbled("the answer has a part that we cannot read")
        return _Tag(number, context, "data", size)

    def peek(self) -> _Tag:
        at = self.at
        tag = self.tag()
        self.at = at
        return tag

    def context(self, number: int) -> int:
        """A whole number that must stand here."""
        t = self.tag()
        if not t.context or t.kind != "data" or t.number != number or not 1 <= t.size <= 4:
            raise Garbled("the answer has a part that we did not expect")
        return self.number(t.size)

    def frame(self, number: int, kind: str) -> None:
        t = self.tag()
        if t.kind != kind or t.number != number:
            raise Garbled("the answer has a part that we did not expect")

    def values(self, until: int, depth: int = 0) -> list[Any]:
        """Everything up to the closing tag `until`, which is taken too."""
        if depth > 12:
            raise Garbled("the answer is nested too deeply")
        out: list[Any] = []
        while True:
            t = self.tag()
            if t.kind == "close":
                if t.number != until:
                    raise Garbled("the answer closes something that was not open")
                return out
            if t.kind == "open":
                out.append(Part(t.number, tuple(self.values(t.number, depth + 1))))
            elif t.context:
                out.append(Part(t.number, self.take(t.size)))
            else:
                out.append(self._plain(t))

    def _plain(self, t: _Tag) -> Any:
        if t.number == 1:
            return bool(t.size)
        data = self.take(t.size)
        if t.number == 0:
            return None
        if t.number in (2, 9) and data:
            n = int.from_bytes(data, "big")
            return n if t.number == 2 else Enum(n)
        if t.number == 3 and data:
            return int.from_bytes(data, "big", signed=True)
        if t.number in (4, 5):
            if len(data) != (4 if t.number == 4 else 8):
                raise Garbled("the answer has a number of the wrong size")
            return struct.unpack(">f" if t.number == 4 else ">d", data)[0]
        if t.number == 7 and data and data[0] in (0, 4, 5):
            try:
                return data[1:].decode({0: "utf-8", 4: "utf-16-be", 5: "latin-1"}[data[0]])
            except UnicodeDecodeError:           # older devices call Latin letters UTF-8
                return data[1:].decode("latin-1")
        if t.number == 8 and data and data[0] < 8 and (len(data) > 1 or not data[0]):
            bits = [bool(b >> i & 1) for b in data[1:] for i in range(7, -1, -1)]
            return tuple(bits[:len(bits) - data[0]])
        if t.number == 12 and len(data) == 4:
            return object_id(int.from_bytes(data, "big"))
        return Other(t.number, data)


def object_id(n: int) -> ObjectId:
    return ObjectId(n >> 22, n & 0x3FFFFF)


def _context(number: int, value: int, size: int | None = None) -> bytes:
    size = size or max(1, (value.bit_length() + 7) // 8)
    return bytes([number << 4 | 8 | size]) + value.to_bytes(size, "big")


def question(number: int, kind: str, obj: ObjectId, properties: list[int], index: int | None = None) -> bytes:
    """An APDU that asks for one property, or for several of one object. We say that we cannot take an answer in pieces."""
    target = _context(0, obj.kind << 22 | obj.number, 4)
    if kind == "property":
        body = target + _context(1, properties[0]) + (b"" if index is None else _context(2, index))
    else:
        body = target + b"\x1e" + b"".join(_context(0, p) for p in properties) + b"\x1f"
    return bytes([0x00, 0x05, number, READ[kind]]) + body


def wrap(apdu: bytes, network: int | None = None, station: bytes = b"") -> bytes:
    """The two envelopes around it: the BACnet network layer, then BACnet/IP."""
    npdu = b"\x01\x04" if network is None else b"\x01\x24" + struct.pack(">HB", network, len(station)) + station + b"\xff"
    return struct.pack(">BBH", 0x81, 0x0A, 4 + len(npdu) + len(apdu)) + npdu + apdu


def unwrap(packet: bytes) -> tuple[bytes, int | None, bytes] | None:
    """The APDU and, behind a router, who sent it. None for anything that is no message to an application."""
    if len(packet) < 6 or packet[0] != 0x81 or int.from_bytes(packet[2:4], "big") != len(packet) or packet[1] not in (0x04, 0x0A, 0x0B):
        return None
    return unwrap_network(packet[10 if packet[1] == 0x04 else 4:])


def unwrap_network(npdu: bytes) -> tuple[bytes, int | None, bytes] | None:
    r = _Reader(npdu)
    try:
        version, control = r.take(2)
        if version != 1 or control & 0x80:
            return None
        network, station = None, b""
        if control & 0x20:
            r.take(2)
            r.take(r.number(1))
        if control & 0x08:
            network = r.number(2)
            station = r.take(r.number(1))
        if control & 0x20:
            r.take(1)
    except Garbled:
        return None
    return npdu[r.at:], network, station


def body(apdu: bytes, kind: str) -> bytes:
    """What an answer says. Raises for every answer that is a refusal."""
    form = apdu[0] >> 4
    if form == 3:
        if apdu[0] & 0x08:
            raise NotLikeThis("the answer comes in pieces")
        if len(apdu) < 3 or apdu[2] != READ[kind]:
            raise Garbled("the device answered something else")
        return apdu[3:]
    if form == 5:
        r = _Reader(apdu[3:])
        pair = [r._plain(r.tag()) for _ in range(2)]
        if not all(isinstance(p, Enum) for p in pair):
            raise Garbled("the device sent an error that we cannot read")
        raise BacnetError(pair[0].value, pair[1].value)
    if form in (6, 7):
        raise NotLikeThis("the device refused this kind of question")
    raise Garbled("the device answered something else")


def one_property(data: bytes) -> tuple[ObjectId, int, int | None, list[Any]]:
    r = _Reader(data)
    obj, prop = object_id(r.context(0)), r.context(1)
    index = r.context(2) if r.peek().number == 2 and r.peek().kind == "data" else None
    r.frame(3, "open")
    values = r.values(3)
    if not r.done:
        raise Garbled("the answer goes on after its end")
    return obj, prop, index, values


def many_properties(data: bytes) -> list[tuple[ObjectId, int, int | None, list[Any] | BacnetError]]:
    r, out = _Reader(data), []
    while not r.done:
        obj = object_id(r.context(0))
        r.frame(1, "open")
        while not (r.peek().kind == "close"):
            prop = r.context(2)
            index = r.context(3) if r.peek().number == 3 and r.peek().kind == "data" else None
            if r.peek().number == 4:
                r.frame(4, "open")
                out.append((obj, prop, index, r.values(4)))
            else:
                r.frame(5, "open")
                pair = r.values(5)
                if len(pair) != 2 or not all(isinstance(p, Enum) for p in pair):
                    raise Garbled("the device sent an error that we cannot read")
                out.append((obj, prop, index, BacnetError(pair[0].value, pair[1].value)))
        r.frame(1, "close")
    return out


# ------------------------------------------------------------------------- one device

class Client:
    TRIES = 3

    def __init__(self, host: str, port: int, network: int | None = None, station: bytes = b"", now=time.monotonic):
        self._to, self._now = (network, station), now
        self._number = int(now() * 1000) % 256
        self._s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._s.connect((host, port))            # from now on, only packets from this address reach us
        self._simple = False                     # the device wants one property at a time

    def _ask(self, kind: str, obj: ObjectId, properties: list[int], index: int | None, until: float) -> bytes:
        # Each try has its own number, and an answer counts only with a number of this question. So one that comes late never meets another.
        wait, mine = (until - self._now()) / self.TRIES, set()
        for _ in range(self.TRIES):
            self._number = (self._number + 1) % 256
            mine.add(self._number)
            self._s.send(wrap(question(self._number, kind, obj, properties, index), *self._to))
            end = min(self._now() + wait, until)
            while (left := end - self._now()) > 0:
                self._s.settimeout(left)
                try:
                    found = unwrap(self._s.recv(2048))
                except TimeoutError:
                    break
                if found and len(found[0]) >= 3 and found[1:] == self._to and found[0][0] >> 4 in (2, 3, 5, 6, 7) \
                        and found[0][1] in mine:
                    return body(found[0], kind)
        raise TimeoutError("the device does not answer")

    def one(self, obj: ObjectId, prop: int, until: float, index: int | None = None) -> list[Any]:
        found, p, i, values = one_property(self._ask("property", obj, [prop], index, until))
        if p != prop or i != index or found.kind != obj.kind or obj.number != ANY_DEVICE and found != obj:
            raise Garbled("the device answered about something else")
        return values

    def several(self, obj: ObjectId, properties: list[int], until: float) -> dict[int, list[Any] | BacnetError]:
        """All in one answer where the device can do that, so a value and what the device says about it belong together."""
        if not self._simple:
            try:
                rows = many_properties(self._ask("properties", obj, properties, None, until))
            except NotLikeThis:
                self._simple = True
            else:
                if any(o != obj or i is not None for o, _, i, _ in rows) or {p for _, p, _, _ in rows} != set(properties):
                    raise Garbled("the device answered about something else")
                return {p: v for _, p, _, v in rows}
        out: dict[int, list[Any] | BacnetError] = {}
        for p in properties:
            try:
                out[p] = self.one(obj, p, until)
            except BacnetError as e:
                out[p] = e
            except NotLikeThis as e:
                raise PointFailed(str(e)) from None
        return out

    def close(self) -> None:
        self._s.close()


def the_one(found: list[Any] | BacnetError, what: str) -> Any:
    if isinstance(found, BacnetError):
        raise found
    if len(found) != 1:
        raise PointFailed(f"the device sent no single {what}")
    return found[0]


def standing(flags: list[Any] | BacnetError, reliability: list[Any] | BacnetError) -> None:
    """What the device itself says about the point. PointFailed if its number does not come from the sensor."""
    if isinstance(flags, BacnetError):
        return                                   # some kinds of objects have none
    bits = the_one(flags, "status")
    if not isinstance(bits, tuple) or len(bits) != 4:
        raise PointFailed("the device sent a status that we cannot read")
    _, fault, by_hand, out = bits
    if fault:
        why = reliability[0].value if isinstance(reliability, list) and reliability and isinstance(reliability[0], Enum) else None
        raise PointFailed("the controller reports a fault of this point" + (f": {UNRELIABLE[why]}" if why in UNRELIABLE else ""))
    if out:
        raise PointFailed("the point is out of service at the controller, so its number may have been typed in")
    if by_hand:
        raise PointFailed("the point is overridden by hand at the controller")


def unit_of(said: Any) -> str:
    if isinstance(said, Enum) and said.value in UNITS:
        return UNITS[said.value]
    raise PointFailed("the device names no unit for this point. Write `unit` beside it" if said == Enum(NO_UNIT) else
                      "the device counts in a unit that we do not know")


class Point(Strict):
    object: str
    unit: str | None = None

    @field_validator("object")
    @classmethod
    def _object(cls, v: str) -> str:
        m = re.fullmatch(r"([a-z-]+)\s*,\s*(\d{1,7})", v)
        if not m or m[1] not in KINDS or m[1] == "device" or int(m[2]) >= ANY_DEVICE:
            raise ValueError(f"{v!r}: write it like \"analog-input,3\". We know {', '.join(k for k in KINDS if k != 'device')}")
        return v

    @field_validator("unit")
    @classmethod
    def _unit(cls, v: str | None) -> str | None:
        if v is not None and v not in UNITS.values():
            raise ValueError(f"unit must be one of {', '.join(dict.fromkeys(UNITS.values()))}")
        return v

    @property
    def id(self) -> ObjectId:
        kind, number = self.object.split(",")
        return ObjectId(KINDS[kind.strip()], int(number))


class Bus(Strict):
    host: str
    port: int = Field(default=47808, ge=1, le=65535)
    network: int | None = Field(default=None, ge=1, le=65534)
    station: int | str | None = None             # its number on that network, or its address in hexadecimal

    @model_validator(mode="after")
    def _both(self):
        if (self.network is None) != (self.station is None):
            raise ValueError("network and station belong together")
        if isinstance(self.station, int) and not 0 <= self.station <= 254:
            raise ValueError("station must be 0 to 254, or an address in hexadecimal")
        self.station_bytes()
        return self

    def station_bytes(self) -> bytes:
        return b"" if self.station is None else bytes([self.station]) if isinstance(self.station, int) else bytes.fromhex(self.station)


class Driver(NetworkDriver):
    Point, Bus = Point, Bus

    def __init__(self, config, now=time.monotonic):
        super().__init__(config, now)
        building_address(self.bus.host, self.practice)
        for c in config.channels:
            p = self.points[c.channel_id]
            if (p.id.kind in STATES) != (c.unit == "state"):
                raise ValueError(f"{c.channel_id}: {p.object} does not fit the unit {c.unit}")
        self._client: Client | None = None

    def open(self) -> None:
        with plain_words():
            self._client = Client(self.bus.host, self.bus.port, self.bus.network, self.bus.station_bytes(), self._now)

    def point(self, channel, until):
        p, state = self.points[channel.channel_id], channel.unit == "state"
        value, flags, reliability, units = (PROPERTIES[x] for x in ("present-value", "status-flags", "reliability", "units"))
        ask = [value, flags, reliability] + ([] if state or p.unit else [units])
        found = self._client.several(p.id, ask, until)
        standing(found[flags], found[reliability])
        raw = the_one(found[value], "value")
        raw = raw.value if isinstance(raw, Enum) else raw
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            raise PointFailed("the device sent no number")
        if isinstance(raw, float) and p.id.kind != KINDS["large-analog-value"]:
            raw = float(f"{raw:.7g}")            # more digits are not in it
        if state:
            return raw, raw
        unit = p.unit or unit_of(the_one(found[units], "unit"))
        if unit != channel.unit and (unit, channel.unit) not in CONVERT:
            raise PointFailed(f"the device counts in {unit}, but the channel is in {channel.unit}")
        return round(CONVERT.get((unit, channel.unit), lambda v: v)(raw), 9), raw

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
