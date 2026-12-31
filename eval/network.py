"""Do our drivers for Modbus and BACnet read what the devices really say?

  python -m eval.network recordings dev|new <folder>     answers of real devices, in public recordings of network traffic
  python -m eval.network devices [--seeds 20]            whole conversations with devices that others programmed, faults included

Recordings: https://kargs.net/captures (BACnet, among them meetings at which makers try their devices together) and the Modbus
files of https://github.com/automayt/ICS-pcap. Split by the hash of the file name: `dev` for writing the driver, `new` sealed.
The judge is a library that others wrote: bacpypes3 for BACnet, pymodbus for Modbus. Both see the same bytes as our driver.
Devices: pymodbus and bacpypes3 play them, on this machine. The faults are ours.

Goals, written before `new` was opened and before seeds from 1000 on were run:
- recordings: at least 99.9% of the values about a point are the same as the judge's, and we refuse at most 1% of the answers it can read;
- devices: no wrong value shown as good, on any network. On a good network every value arrives. No command that does not read.
Seeds below 1000 were used while writing the driver, so report others. `new` and seeds 1000 to 1039 have been seen now.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import random
import struct
import threading
import time
from collections import Counter
from pathlib import Path

from copilot.contracts import DeviceConfig
from copilot.sensors import registry
from copilot.sensors.drivers import bacnet, modbus
from copilot.sensors.network import PointFailed

OUT = Path("results/network.json")


# ------------------------------------------------------------------ recordings

def frames(data: bytes):
    """(link type, bytes) for every frame in a pcap or pcapng file."""
    if data[:4] == b"\x0a\x0d\x0d\x0a":
        at, order, links = 0, "<", []
        while at + 12 <= len(data):
            kind = int.from_bytes(data[at:at + 4], "little" if order == "<" else "big")
            if data[at:at + 4] == b"\x0a\x0d\x0d\x0a":
                order, links = "<" if data[at + 8:at + 12] == b"\x4d\x3c\x2b\x1a" else ">", []
            size = struct.unpack(order + "I", data[at + 4:at + 8])[0]
            if size < 12:
                return
            body = data[at + 8:at + size - 4]
            if kind == 1:
                links.append(struct.unpack(order + "H", body[:2])[0])
            elif kind == 6:
                n, _, _, kept = struct.unpack(order + "IIII", body[:16])
                yield links[n], body[20:20 + kept]
            elif kind == 3 and links:
                yield links[0], body[4:]
            at += size
        return
    order = {b"\xd4\xc3\xb2\xa1": "<", b"\x4d\x3c\xb2\xa1": "<", b"\xa1\xb2\xc3\xd4": ">", b"\xa1\xb2\x3c\x4d": ">"}.get(data[:4])
    if order is None:
        return
    link, at = struct.unpack(order + "I", data[20:24])[0], 24
    while at + 16 <= len(data):
        size = struct.unpack(order + "I", data[at + 8:at + 12])[0]
        yield link, data[at + 16:at + 16 + size]
        at += 16 + size


def _ip(link: int, f: bytes) -> tuple[int, bytes, bytes, tuple] | None:
    """(protocol, header and data behind IP, nothing, addresses)."""
    if link == 1:
        kind, at = int.from_bytes(f[12:14], "big"), 14
        if kind == 0x8100:
            kind, at = int.from_bytes(f[16:18], "big"), 18
    elif link == 113:
        kind, at = int.from_bytes(f[14:16], "big"), 16
    else:
        return None
    if kind != 0x0800 or len(f) < at + 20 or int.from_bytes(f[at + 6:at + 8], "big") & 0x3FFF:       # no pieces of larger packets
        return None
    size = int.from_bytes(f[at + 2:at + 4], "big")
    head = (f[at] & 15) * 4
    return f[at + 9], f[at + head:at + size], b"", (f[at + 12:at + 16], f[at + 16:at + 20])


def npdus(link: int, f: bytes):
    """The BACnet network message in a frame: over IP, over Ethernet, or from an RS485 line."""
    if link == 1 and int.from_bytes(f[12:14], "big") <= 1500 and f[14:17] == b"\x82\x82\x03":
        yield f[17:14 + int.from_bytes(f[12:14], "big")]
    elif link == 165:
        m = f[2:] if f[:2] == b"\x55\xff" else f
        if len(m) > 8 and m[0] in (5, 6):
            size = int.from_bytes(m[3:5], "big")
            if len(m) >= 6 + size:
                yield m[6:6 + size]
    elif (ip := _ip(link, f)) and ip[0] == 17:
        udp = ip[1][8:]
        if len(udp) > 6 and udp[0] == 0x81 and udp[1] in (4, 10, 11) and int.from_bytes(udp[2:4], "big") == len(udp):
            yield udp[10 if udp[1] == 4 else 4:]


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return a == b or math.isnan(a) and math.isnan(b)
    return type(a) is type(b) and a == b


def _judge_value(tags) -> list | None:
    """The plain values of a list of tags, as the other library decodes them. None if there is something larger inside."""
    from bacpypes3 import primitivedata as p

    out, tags = [], list(tags)
    if tags and tags[0].tag_class.name == "opening":          # it keeps the brackets around the value
        tags = tags[1:-1]
    for t in tags:
        if t.tag_class.name != "application":
            return None
        n = int(t.tag_number)
        if n == 1:
            out.append(bool(t.tag_lvt))
            continue
        kinds = {0: p.Null, 2: p.Unsigned, 3: p.Integer, 4: p.Real, 5: p.Double, 7: p.CharacterString, 8: p.BitString, 9: p.Enumerated, 12: p.ObjectIdentifier}
        if n not in kinds:
            out.append(bacnet.Other(n, bytes(t.tag_data)))
            continue
        v = kinds[n].decode(p.TagList([t]))
        out.append(None if n == 0 else int(v) if n in (2, 3) else float(v) if n in (4, 5) else str(v) if n == 7 else
                   tuple(bool(b) for b in v) if n == 8 else bacnet.Enum(int(v)) if n == 9 else bacnet.ObjectId(int(v[0]), int(v[1])))
    return out


def judge(apdu: bytes):
    """[(object, property, index, values)] as bacpypes3 reads this answer. Its error class for a refusal by the device."""
    from bacpypes3.apdu import APDU, ReadPropertyACK, ReadPropertyMultipleACK
    from bacpypes3.pdu import PDU

    a = APDU.decode(PDU(apdu))
    plain = lambda any_: _judge_value(any_.tagList)  # noqa: E731
    if apdu[2] == 12:
        x = ReadPropertyACK.decode(a)
        return [(bacnet.ObjectId(int(x.objectIdentifier[0]), int(x.objectIdentifier[1])), int(x.propertyIdentifier),
                 None if x.propertyArrayIndex is None else int(x.propertyArrayIndex), plain(x.propertyValue))]
    x, out = ReadPropertyMultipleACK.decode(a), []
    for r in x.listOfReadAccessResults:
        obj = bacnet.ObjectId(int(r.objectIdentifier[0]), int(r.objectIdentifier[1]))
        for e in r.listOfResults or []:
            index = None if e.propertyArrayIndex is None else int(e.propertyArrayIndex)
            if e.readResult.propertyAccessError is not None:
                err = e.readResult.propertyAccessError
                values = ("error", int(err.errorClass), int(err.errorCode))
            else:
                values = plain(e.readResult.propertyValue)
            out.append((obj, int(e.propertyIdentifier), index, values))
    return out


def ours(apdu: bytes):
    kind = {12: "property", 14: "properties"}[apdu[2]]
    data = bacnet.body(apdu, kind)
    rows = [bacnet.one_property(data)] if kind == "property" else bacnet.many_properties(data)
    return [(o, p, i, ("error", v.kind, v.code) if isinstance(v, bacnet.BacnetError) else
             None if any(isinstance(x, bacnet.Part) for x in v) else v) for o, p, i, v in rows]


def equal(a, b) -> bool:
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


SENSOR = {85, 103, 111, 117}


def recordings(folder: Path, show: int = 0) -> dict:
    seen, c, files, odd = set(), Counter(), set(), []
    for f in sorted(folder.iterdir()):
        for link, frame in frames(f.read_bytes()):
            for npdu in npdus(link, frame):
                found = bacnet.unwrap_network(npdu)
                if not found or len(found[0]) < 4 or found[0][0] >> 4 != 3 or found[0][0] & 8 or found[0][2] not in (12, 14):
                    continue
                key = found[0][:1] + found[0][2:]         # the same answer again, with another number, is not another test
                if key in seen:
                    continue
                seen.add(key)
                files.add(f.name)
                c["answers"] += 1
                try:
                    want = judge(found[0])
                except Exception as e:
                    want = e
                try:
                    got = ours(found[0])
                except (OSError, PointFailed, bacnet.NotLikeThis) as e:
                    got = e
                if isinstance(want, Exception) or isinstance(got, Exception):
                    kind = "both_refuse" if isinstance(want, Exception) and isinstance(got, Exception) else \
                        "only_we_refuse" if isinstance(got, Exception) else "only_the_judge_refuses"
                    c[kind] += 1
                    if kind != "both_refuse":
                        odd.append((f.name, kind, repr(want)[:160], repr(got)[:160], found[0].hex()[:240]))
                    continue
                right = len(want) == len(got)
                for w, g in zip(want, got):
                    c["values"] += 1
                    same = w[:3] == g[:3] and equal(w[3], g[3])
                    c["values_same"] += same
                    if w[1] in SENSOR:
                        c["about_a_point"] += 1
                        c["about_a_point_same"] += same
                    c["larger_parts"] += g[3] is None
                    right &= same
                    if not same:
                        odd.append((f.name, "differs", repr(w)[:200], repr(g)[:200]))
                c["answers_same"] += right
    for o in odd[:show]:
        print(*o, sep="\n   ")
    return {"files": len(list(folder.iterdir())), "files_with_answers": len(files), **c}


def modbus_recordings(files: list[Path]) -> dict:
    """Pairs each question with its answer, and lets both libraries read the answer."""
    from pymodbus.framer import FramerSocket

    c, asked, codes = Counter(), {}, {v: k for k, v in modbus.READ.items()}
    for f in files:
        for link, frame in frames(f.read_bytes()):
            ip = _ip(link, frame)
            if not ip or ip[0] != 6 or len(ip[1]) < 20:
                continue
            ports, data = struct.unpack(">HH", ip[1][:4]), ip[1][(ip[1][12] >> 4) * 4:]
            if 502 not in ports or len(data) < 9 or int.from_bytes(data[4:6], "big") + 6 != len(data):
                continue
            pdu, side = data[7:], (*ip[3], *ports)
            if ports[1] == 502:
                if pdu[0] in codes and len(pdu) == 5:
                    asked[side, data[:2], data[6]] = pdu
                continue
            q = asked.pop(((side[1], side[0], side[3], side[2]), data[:2], data[6]), None)
            if q is None:
                continue
            c["answers"] += 1
            table, count = codes[q[0]], int.from_bytes(q[3:5], "big")
            want = FramerSocket(False, None).handleFrame(data, 0, 0)[1]
            try:
                got = modbus.answer(pdu, table, count)
            except (PointFailed, OSError):
                c["refused_by_the_device" if want.isError() else "only_we_refuse"] += 1
                continue
            if table in ("coil", "discrete"):
                bits = [bool(b >> i & 1) for b in got for i in range(8)][:count]
                c["same"] += bits == [bool(b) for b in want.bits[:count]]
            else:
                c["same"] += list(struct.unpack(f">{count}H", got)) == list(want.registers)
    return {"files": len(files), **c}


# --------------------------------------------------------------------- devices

class Loop:
    """An event loop in a thread of its own, for the two libraries."""

    def __init__(self):
        self.loop = asyncio.SelectorEventLoop()       # the other kind stops listening on Windows when a client hangs up
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def do(self, coroutine, seconds=20):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(seconds)

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


class Line:
    """The network between the driver and the device. `trouble` says what happens to the answers. It notes every command it sees."""

    TROUBLE = ("lost", "late", "twice", "closed", "damaged")

    def __init__(self, target: int, udp: bool, rng: random.Random, command):
        self.target, self.udp, self.rng, self.command = target, udp, rng, command
        self.trouble: str | None = None
        self.commands: Counter = Counter()

    async def open(self):
        loop = asyncio.get_running_loop()
        if self.udp:
            line = self

            class Front(asyncio.DatagramProtocol):
                def __init__(self):
                    self.backs = {}

                def connection_made(self, transport):
                    self.transport = transport

                def datagram_received(self, data, address):
                    line.commands[line.command(data)] += 1
                    loop.create_task(self.forward(data, address))

                async def forward(self, data, address):
                    if address not in self.backs:
                        front = self

                        class Back(asyncio.DatagramProtocol):
                            def datagram_received(self, answer, _):
                                loop.create_task(line.deliver(answer, lambda d: front.transport.sendto(d, address), None))
                        self.backs[address], _ = await loop.create_datagram_endpoint(Back, remote_addr=("127.0.0.1", line.target))
                    self.backs[address].sendto(data)

            transport, _ = await loop.create_datagram_endpoint(Front, local_addr=("127.0.0.1", 0))
            self.port, self.close = transport.get_extra_info("sockname")[1], transport.close
            return

        async def serve(reader, writer):
            back_r, back_w = await asyncio.open_connection("127.0.0.1", self.target)

            async def up():
                while data := await reader.read(4096):
                    self.commands[self.command(data)] += 1
                    back_w.write(data)
                back_w.close()

            async def down():
                while data := await back_r.read(4096):
                    await self.deliver(data, writer.write, writer.close)
                writer.close()
            await asyncio.gather(up(), down(), return_exceptions=True)
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        self.port, self.close = server.sockets[0].getsockname()[1], server.close

    async def deliver(self, data: bytes, send, hang_up) -> None:
        t = self.trouble if self.rng.random() < 0.2 else None
        if t == "lost":
            return
        if t == "late":
            await asyncio.sleep(self.rng.uniform(0.05, 1.0))
        if t == "damaged":
            data = bytearray(data)
            for _ in range(self.rng.randint(1, 3)):
                data[self.rng.randrange(len(data))] ^= 1 << self.rng.randrange(8)
            data = bytes(data)
        if t == "closed" and hang_up:
            send(data[:self.rng.randrange(len(data))])
            return hang_up()
        send(data)
        if t == "twice":
            send(data)


class Tally:
    def __init__(self):
        self.c, self.why, self.ms, self.bad = Counter(), Counter(), [], []

    def round(self, driver, truth: dict, unusable: set, trouble: str | None) -> bool:
        """One reading of the whole device, as the collector does it. `truth` is what the device holds during that time."""
        began = time.perf_counter()
        name = trouble or "good network"
        try:
            readings = driver.read()
        except Exception as e:
            self.c[f"{name}: no answer"] += len(truth)
            self.why[f"{name}: {type(e).__name__}: {e}"] += 1
            if not isinstance(e, OSError):
                self.bad.append((name, repr(e)))
            return False
        self.ms.append(1000 * (time.perf_counter() - began))
        for r in readings:
            want = truth[r.channel_id]
            if r.value is None:
                kind = "rightly refused" if r.channel_id in unusable else "no value"
            elif r.channel_id in unusable or abs(r.value - want) > 1e-6 * (abs(want) + 100):
                kind = "WRONG"
                self.bad.append((name, r.model_dump(), want))
            else:
                kind = "right"
            self.c[f"{name}: {kind}"] += 1
        return True


def _device(driver: str, bus: dict, channels: dict[str, tuple[str, dict]], timeout: float) -> DeviceConfig:
    return DeviceConfig.model_validate({
        "device_id": "d", "model": "Test", "driver": driver, "zone_id": "z", "interval_s": 1, "timeout_s": timeout, "bus": bus,
        "options": {"points": {c: p for c, (_, p) in channels.items()}},
        "channels": [{"channel_id": c, "measurand": "air_unit_point", "unit": u, "range": [-1e30, 1e30], "resolution": 0.1, "may_claim": ["air_unit_point"]}
                     for c, (u, _) in channels.items()]})


def _talk(tally: Tally, loop: Loop, line: Line, config: DeviceConfig, move, unusable: set, rounds: int, troubles) -> None:
    for trouble in (None, *troubles):
        line.trouble, driver = trouble, None
        for _ in range(rounds):
            truth = loop.do(move())
            if driver is None:
                driver = registry.create(config)
                try:
                    driver.open()
                except OSError:
                    driver = None
                    continue
            if not tally.round(driver, truth, unusable, trouble):
                driver.close()
                driver = None
        if driver:
            driver.close()
        line.trouble = None


def modbus_device(tally: Tally, loop: Loop, seed: int, rounds: int) -> Counter:
    from pymodbus import FramerType
    from pymodbus.client.mixin import ModbusClientMixin as M
    from pymodbus.server import ModbusTcpServer
    from pymodbus.simulator import DataType, SimData, SimDevice

    rng, way = random.Random(seed), ("tcp", "rtu", "serial")[seed % 3]
    points, channels, unusable, at = {}, {}, set(), rng.randrange(1000)
    for i in range(12):
        table = rng.choice(["input", "holding", "input", "holding", "coil", "discrete"])
        bits, kind = table in ("coil", "discrete"), rng.choice(list(modbus.TYPES))
        p = {"table": table, "address": at} if bits else {
            "table": table, "address": at, "type": kind, "words": rng.choice(["big", "little"]), "scale": rng.choice([1, 0.1, 0.01, 10]), "offset": rng.choice([0, 0, -40])}
        if not bits and rng.random() < 0.15:
            unusable.add(f"c{i}")                         # the device has no sensor there, and says so in its own way
            if kind.startswith("float"):
                p["broken"] = math.nan
            else:
                p["missing"] = [32767 if kind != "uint16" else 65535]
                p["broken"] = p["missing"][0]
        points[f"c{i}"] = p
        channels[f"c{i}"] = ("state" if bits else "pct", {k: v for k, v in p.items() if k != "broken"})
        at += rng.choice([4, 5, 9])
    channels["none"] = ("pct", {"table": "input", "address": at + 500})
    unusable.add("none")
    codes, held, truth = {1: "coil", 2: "discrete", 3: "holding", 4: "input"}, {}, {}

    async def move():
        for c, p in points.items():
            if p["table"] in ("coil", "discrete"):
                held[p["table"], p["address"]] = [rng.random() < 0.5]
                truth[c] = float(held[p["table"], p["address"]][0])
                continue
            size = struct.calcsize(modbus.TYPES[p["type"]]) * 8
            v = p.get("broken")
            if v is None and p["type"].startswith("float"):
                v = struct.unpack(modbus.TYPES[p["type"]], struct.pack(modbus.TYPES[p["type"]], rng.uniform(-5000, 5000)))[0]
            elif v is None:
                low = -(2 ** (min(size, 48) - 1)) if p["type"][0] == "i" else 0
                v = rng.randint(low, 2 ** (min(size, 48) - 1) - 2)
            truth[c] = v * p["scale"] + p["offset"]
            for i, word in enumerate(M.convert_to_registers(v, M.DATATYPE[p["type"].upper()], word_order=p["words"])):
                held[p["table"], p["address"] + i] = word
        return dict(truth) | {"none": 0.0}

    async def fresh(code, first, address, count, registers, values):
        if code in (1, 2):                                # sixteen of them share one register here
            if v := held.get((codes[code], address)):
                bit, at_ = 1 << address % 16, address // 16 - first
                registers[at_] = registers[at_] | bit if v[0] else registers[at_] & ~bit
            return
        for i in range(count):
            v = held.get((codes.get(code), address + i))
            if v is not None:
                registers[address - first + i] = v

    async def start():
        block = [SimData(0, count=at + 100, values=0, datatype=DataType.REGISTERS)]
        bits = [SimData(0, count=at + 100, values=False, datatype=DataType.BITS)]
        server = ModbusTcpServer(SimDevice(7, (bits, bits, block, block), action=fresh), address=("127.0.0.1", 0),
                                 framer=FramerType.SOCKET if way == "tcp" else FramerType.RTU)
        await server.listen()
        line = Line(server.transport.sockets[0].getsockname()[1], False, random.Random(seed + 1), lambda d: f"modbus {d[7 if way == 'tcp' else 1]}")
        await line.open()
        return server, line
    server, line = loop.do(start())
    bus = {"serial": f"socket://127.0.0.1:{line.port}", "unit": 7} if way == "serial" else {"host": "127.0.0.1", "port": line.port, "unit": 7, "framing": way}
    # On a network TCP itself finds damage. On a serial line only the check sum of the message does, so that is where we try it.
    troubles = ("lost", "late", "closed") if way == "tcp" else Line.TROUBLE
    _talk(tally, loop, line, _device("modbus" if way == "serial" else "practice_modbus", bus, channels, 1.0), move, unusable, rounds, troubles)
    line.close()
    loop.do(server.shutdown())
    return line.commands


def bacnet_device(tally: Tally, loop: Loop, seed: int, rounds: int) -> Counter:
    from bacpypes3.app import Application
    from bacpypes3.basetypes import Reliability, StatusFlags
    from bacpypes3 import object as plain               # these say what we tell them to say about themselves
    from bacpypes3.local.device import DeviceObject
    from bacpypes3.local.networkport import NetworkPortObject

    rng, simple = random.Random(seed), seed % 4 == 3              # every fourth device cannot answer about several properties at once
    port, objects, channels, unusable, state = 47900 + seed % 90, {}, {}, set(), {}
    units = {"degreesCelsius": ("degC", lambda v: v), "degreesFahrenheit": ("degC", lambda v: (v - 32) / 1.8), "percent": ("pct", lambda v: v),
             "wattHours": ("kWh", lambda v: v / 1000), "partsPerMillion": ("ppm", lambda v: v), "kilopascals": ("hPa", lambda v: v * 10)}

    def build():
        for i in range(12):
            c, number = f"c{i}", rng.randrange(1, 4_000_000)
            kind = rng.choice(["analog-input", "analog-input", "analog-value", "binary-input", "multi-state-value"])
            trouble = rng.choice([None] * 6 + ["fault", "overridden", "out", "unit"])
            flags = StatusFlags([rng.randrange(2), int(trouble == "fault"), int(trouble == "overridden"), int(trouble == "out")])
            more = {"statusFlags": flags, "outOfService": trouble == "out", "objectIdentifier": f"{kind},{number}", "objectName": f"{c}-{number}"}
            if trouble == "fault" and kind == "analog-input":
                more["reliability"] = Reliability("openLoop")
            if kind.startswith("analog"):
                unit = rng.choice(list(units))
                channels[c] = ("degC" if trouble == "unit" else units[unit][0], {"object": f"{kind},{number}"})
                make = plain.AnalogInputObject if kind == "analog-input" else plain.AnalogValueObject
                objects[c], state[c] = make(units="volts" if trouble == "unit" else unit, presentValue=0.0, **more), units[unit][1]
            else:
                trouble = None if trouble == "unit" else trouble
                channels[c] = ("state", {"object": f"{kind},{number}"})
                objects[c] = plain.BinaryInputObject(presentValue="inactive", **more) if kind == "binary-input" else \
                    plain.MultiStateValueObject(presentValue=1, numberOfStates=9, **more)
            if trouble:
                unusable.add(c)
        channels["none"] = ("pct", {"object": "analog-input,4000001"})
        unusable.add("none")

    async def move():
        truth = {"none": 0.0}
        for c, o in objects.items():
            kind = channels[c][1]["object"]
            if kind.startswith("analog"):
                v = struct.unpack(">f", struct.pack(">f", rng.uniform(-50, 900)))[0]
                o.presentValue, truth[c] = v, state[c](v)
            elif kind.startswith("binary"):
                v = rng.randrange(2)
                o.presentValue, truth[c] = v, float(v)
            else:
                o.presentValue = truth[c] = rng.randint(1, 9)
        return truth

    async def start():
        build()

        class App(Application):
            pass
        if simple:
            async def refuse(self, apdu):
                from bacpypes3.errors import UnrecognizedService
                raise UnrecognizedService()
            App.do_ReadPropertyMultipleRequest = refuse
        app = App.from_object_list([DeviceObject(objectIdentifier=f"device,{seed + 1}", objectName="Test", vendorIdentifier=999),
                                    NetworkPortObject(f"127.0.0.1/24:{port}", objectIdentifier="network-port,1", objectName="Port"), *objects.values()])
        for layer in app.link_layers.values():            # see lab/devices.py
            await layer.server.ready()
            layer.server.local_protocol.destination = None
        line = Line(port, True, random.Random(seed + 1), lambda d: f"bacnet {d[9]}")
        await line.open()
        return app, line
    app, line = loop.do(start())
    _talk(tally, loop, line, _device("practice_bacnet", {"host": "127.0.0.1", "port": line.port}, channels, 1.5), move, unusable, rounds, ("lost", "late", "twice"))
    line.close()

    async def stop():
        app.close()
    loop.do(stop())
    return line.commands


def devices(seeds: range, rounds: int = 6, show: int = 0) -> dict:
    out = {}
    for name, run in (("modbus", modbus_device), ("bacnet", bacnet_device)):
        tally, commands, loop = Tally(), Counter(), Loop()
        for seed in seeds:
            commands += run(tally, loop, seed, rounds)
        loop.stop()
        for b in tally.bad[:show]:
            print(name, *b)
        if show:
            print(name, dict(tally.why))
        reads = {f"modbus {c}" for c in modbus.READ.values()} | {f"bacnet {c}" for c in bacnet.READ.values()}
        ms = sorted(tally.ms)
        out[name] = {"devices": len(seeds), **dict(sorted(tally.c.items())), "commands": sum(commands.values()),
                     "commands_that_do_not_read": sum(n for c, n in commands.items() if c not in reads),
                     "ms_for_13_points": {"median": round(ms[len(ms) // 2], 1), "p95": round(ms[int(len(ms) * 0.95)], 1)}}
    return out


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m eval.network", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    kinds = parser.add_subparsers(dest="kind", required=True)
    r = kinds.add_parser("recordings")
    r.add_argument("split", choices=["dev", "new"])
    r.add_argument("folder", type=Path)
    d = kinds.add_parser("devices")
    d.add_argument("--seeds", type=int, default=20)
    d.add_argument("--first", type=int, default=0)
    for p in (r, d):
        p.add_argument("--show", type=int, default=0)
        p.add_argument("--publish", action="store_true")
    a = parser.parse_args()
    if a.kind == "recordings":
        names = {"dev": ["Modbus.pcap"], "new": ["MODBUS-TestDataPart1.pcap", "MODBUS-TestDataPart2.pcap"]}[a.split]
        found = {"bacnet": recordings(a.folder / a.split, a.show), "modbus": modbus_recordings([a.folder / "modbus" / n for n in names])}
    else:
        logging.disable(logging.CRITICAL)             # the libraries report every message that we damage
        found = devices(range(a.first, a.first + a.seeds), show=a.show)
    print(json.dumps(found, indent=1))
    if a.publish and getattr(a, "split", "new") == "new":
        old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
        OUT.write_text(json.dumps(old | {a.kind: found}, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
