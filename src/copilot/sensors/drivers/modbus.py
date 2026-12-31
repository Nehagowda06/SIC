"""Any device that speaks Modbus: electricity meters, thermostats, controllers. Reading only.

bus: {host: 192.168.1.50}                        Modbus TCP. Also `port` (502) and `unit` (1)
bus: {host: 192.168.1.50, framing: rtu, unit: 3} a simple converter that passes serial messages through a network
bus: {serial: /dev/ttyUSB0, baud: 9600, parity: N, stop_bits: 1, unit: 3}      RS485 on a USB adapter. Needs pip install -e ".[serial]"
options:
  points:
    <channel_id>: {table: input, address: 0, type: float32}

- `table`: input, holding, coil or discrete. `address` counts from 0, as on the wire: "30001" in a manual is input register 0,
  and "40001" is holding register 0.
- `type`: int16, uint16, int32, uint32, int64, uint64, float32 or float64. `words: little` if the lower word comes first.
- value = number x `scale` + `offset`. `missing` lists the numbers that the device sends when it has no value, such as [32767].

THE CODES IN `READ` ARE THE ONLY COMMANDS IN THIS FILE. All four read. Modbus has no passwords: anyone in its network can command
a device, so we must never add a code that writes. Modbus also names no units, so a wrong entry gives a wrong value: compare the
first readings with the display of the device.

A serial message (`serial`, or `framing: rtu`) does not say which question it answers. If one arrives twice, each later answer could be
taken for the register before it, with a correct check sum. So every round ends with a question of another kind (`in_step`). If its
answer does not fit, nothing of that round is a reading.
"""

from __future__ import annotations

import math
import socket
import struct
import time
from typing import Literal

from pydantic import Field, model_validator

from ..network import NetworkDriver, PointFailed, Strict, building_address, plain_words

READ = {"coil": 1, "discrete": 2, "holding": 3, "input": 4}
TYPES = {"int16": ">h", "uint16": ">H", "int32": ">i", "uint32": ">I", "int64": ">q", "uint64": ">Q", "float32": ">f", "float64": ">d"}
REFUSED = {1: "the device does not know this kind of request", 2: "the device has no such register",
           3: "the device refuses this request", 4: "the device could not read it", 5: "the device needs more time",
           6: "the device is busy"}
SILENT = {10: "the converter found no way to the device", 11: "the device behind the converter does not answer"}


class Garbled(OSError):
    """An answer that is not one to our question. Nothing in it can be trusted."""


class Point(Strict):
    table: Literal["input", "holding", "coil", "discrete"]
    address: int = Field(ge=0, le=65535)
    type: Literal[tuple(TYPES)] = "uint16"
    words: Literal["big", "little"] = "big"
    scale: float = Field(default=1.0, allow_inf_nan=False)
    offset: float = Field(default=0.0, allow_inf_nan=False)
    missing: list[int] = []

    @property
    def bits(self) -> bool:
        return self.table in ("coil", "discrete")

    @property
    def count(self) -> int:
        return 1 if self.bits else struct.calcsize(TYPES[self.type]) // 2

    @model_validator(mode="after")
    def _fits(self):
        if self.scale == 0 or self.address + self.count > 65536:
            raise ValueError("scale must not be 0, and the registers must exist")
        return self


class Bus(Strict):
    host: str | None = None
    port: int = Field(default=502, ge=1, le=65535)
    framing: Literal["tcp", "rtu"] = "tcp"
    serial: str | None = None
    baud: int = 9600
    parity: Literal["N", "E", "O"] = "N"
    stop_bits: Literal[1, 2] = 1
    unit: int = Field(default=1, ge=0, le=255)

    @model_validator(mode="after")
    def _one_way(self):
        if (self.host is None) == (self.serial is None):
            raise ValueError("bus needs either host or serial")
        if self.serial:
            self.framing = "rtu"
        return self


def crc(data: bytes) -> bytes:
    c = 0xFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = c >> 1 ^ 0xA001 if c & 1 else c >> 1
    return c.to_bytes(2, "little")


def request(table: str, register: int, count: int) -> bytes:
    return struct.pack(">BHH", READ[table], register, count)


def answer(pdu: bytes, table: str, count: int) -> bytes:
    """The data in an answer to that request."""
    code = READ[table]
    if len(pdu) == 2 and pdu[0] == code | 0x80:
        if pdu[1] in SILENT:
            raise ConnectionError(SILENT[pdu[1]])
        raise PointFailed(REFUSED.get(pdu[1], f"the device refused (code {pdu[1]})"))
    size = (count + 7) // 8 if table in ("coil", "discrete") else 2 * count
    if len(pdu) != 2 + size or pdu[0] != code or pdu[1] != size:
        raise Garbled("the device sent an answer that does not fit the question")
    return pdu[2:]


def decode(data: bytes, p: Point) -> tuple[float, float | int]:
    if p.bits:
        raw: float | int = data[0] & 1
        return raw, raw
    if p.words == "little":
        data = b"".join(data[i:i + 2] for i in reversed(range(0, len(data), 2)))
    raw = struct.unpack(TYPES[p.type], data)[0]
    if raw in p.missing:
        raise PointFailed(f"the device says that it has no value (it sent {raw})")
    if not math.isfinite(raw):
        raise PointFailed("the device says that it has no value")
    if p.type == "float32":
        raw = float(f"{raw:.7g}")            # more digits are not in it
    value = raw * p.scale + p.offset
    if not math.isfinite(value):
        raise PointFailed("the device sent a number that is far too large")
    return round(value, 9), raw


def holds_a_message(data: bytes) -> bool:
    """Is there a whole serial message in it, and not only the noise of a line that changes direction?"""
    return any(crc(data[:n]) == b"\x00\x00" for n in range(5, min(len(data), 260) + 1))


class _Tcp:
    def __init__(self, host: str, port: int, timeout: float):
        self._s = socket.create_connection((host, port), timeout=timeout)
        self._s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def send(self, data: bytes) -> None:
        self._s.sendall(data)

    def receive(self, n: int, left: float) -> bytes:
        self._s.settimeout(max(left, 0.001))
        try:
            return self._s.recv(n)
        except TimeoutError:
            raise TimeoutError("the device does not answer") from None

    def forget(self) -> bytes:
        """Throw away what is still lying there, and say what it was."""
        self._s.settimeout(0)
        found = b""
        try:
            while piece := self._s.recv(4096):
                found = (found + piece)[:4096]
        except BlockingIOError:
            pass
        return found

    def close(self) -> None:
        self._s.close()


class _Serial:
    def __init__(self, bus: Bus, timeout: float):
        import serial

        self._s = serial.serial_for_url(bus.serial, baudrate=bus.baud, parity=bus.parity, stopbits=bus.stop_bits, timeout=timeout)

    def send(self, data: bytes) -> None:
        self._s.write(data)

    def receive(self, n: int, left: float) -> bytes:
        self._s.timeout = max(left, 0.001)
        return self._s.read(1)

    def forget(self) -> bytes:
        found = b""
        while len(found) < 4096 and (n := self._s.in_waiting):
            found += self._s.read(n)
        self._s.reset_input_buffer()
        return found

    def close(self) -> None:
        self._s.close()


class Client:
    """One question at a time. After any doubt about an answer the caller closes it, so a late answer never meets a new question."""

    def __init__(self, bus: Bus, timeout: float, now=time.monotonic):
        self._bus, self._now, self._number, self._last = bus, now, 0, None
        self._line = _Serial(bus, timeout) if bus.serial else _Tcp(bus.host, bus.port, timeout)

    def _take(self, n: int, until: float) -> bytes:
        got = b""
        while len(got) < n:
            left = until - self._now()
            piece = self._line.receive(n - len(got), left) if left > 0 else None
            if piece:
                got += piece
            elif self._bus.serial and left > 0:
                continue
            elif piece == b"":
                raise ConnectionError("the device closed the connection")
            else:
                raise TimeoutError("the device does not answer")
        return got

    def read(self, table: str, register: int, count: int, until: float) -> bytes:
        pdu = request(table, register, count)
        left_over = self._line.forget()
        if self._bus.framing == "tcp":
            self._number = self._number % 65535 + 1
            self._line.send(struct.pack(">HHHB", self._number, 0, len(pdu) + 1, self._bus.unit) + pdu)
            number, protocol, size, unit = struct.unpack(">HHHB", self._take(7, until))
            if number != self._number or protocol != 0 or unit != self._bus.unit or not 3 <= size <= 254:
                raise Garbled("the device sent an answer to something else")
            return answer(self._take(size - 1, until), table, count)
        if self._last and holds_a_message(left_over):
            raise Garbled("an answer came that belongs to no question")
        self._last = table
        head = bytes([self._bus.unit])
        self._line.send(head + pdu + crc(head + pdu))
        start = self._take(3, until)
        whole = start + self._take(2 if start[1] & 0x80 else min(start[2], 250) + 2, until)
        if crc(whole[:-2]) != whole[-2:] or whole[0] != self._bus.unit:
            raise Garbled("the message was damaged on the way")
        return answer(whole[1:-2], table, count)

    def in_step(self, until: float) -> None:
        """Asks with another command than the last time. Every answer repeats the command, also a refusal, so one that is late shows."""
        try:
            self.read("input" if self._last != "input" else "holding", 0, 1, until)
        except PointFailed:
            pass                             # refused, and with the right command: the answers are in step

    def close(self) -> None:
        self._line.close()


class Driver(NetworkDriver):
    Point, Bus = Point, Bus

    def __init__(self, config, now=time.monotonic):
        super().__init__(config, now)
        if self.bus.host:
            building_address(self.bus.host, self.practice)
        elif self.practice:
            raise ValueError(f"{config.device_id}: a practice device has a host, not a serial port")
        self._client: Client | None = None

    def open(self) -> None:
        with plain_words():
            self._client = Client(self.bus, self.config.timeout_s, self._now)

    @property
    def numbered(self) -> bool:
        return self.bus.framing == "tcp"

    def in_step(self, until: float) -> None:
        self._client.in_step(until)

    def point(self, channel, until):
        p = self.points[channel.channel_id]
        return decode(self._client.read(p.table, p.address, p.count, until), p)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
