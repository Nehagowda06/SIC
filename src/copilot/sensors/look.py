"""See what a device in the building offers, before writing it into the inventory. It only reads.

  python -m copilot.sensors.look bacnet 192.168.1.60                         every point: name, value, unit
  python -m copilot.sensors.look bacnet 192.168.1.60 --device 1200 --network 5 --station 12
  python -m copilot.sensors.look modbus 192.168.1.50 --table input --from 0 --count 20      registers, read in the usual ways
  python -m copilot.sensors.look modbus --serial /dev/ttyUSB0 --unit 3 --table holding

Ask only devices that you may ask. Compare what it prints with the display of the device.
"""

from __future__ import annotations

import argparse
import struct
import sys
import time

from .drivers import bacnet, modbus
from .network import PointFailed, building_address


def bacnet_points(client: bacnet.Client, limit: int, wait: float, number: int = bacnet.ANY_DEVICE):
    """(object, name, value, unit, what is wrong) for each point that can be a sensor. The list is read entry by entry, because a
    long one does not fit into a single answer."""
    prop, end = bacnet.PROPERTIES, lambda: time.monotonic() + wait  # noqa: E731
    device = bacnet.ObjectId(bacnet.KINDS["device"], number)
    names = {n: k for k, n in bacnet.KINDS.items() if k != "device"}
    try:
        count = client.one(device, prop["object-list"], end(), 0)[0]
    except bacnet.BacnetError as e:
        raise PointFailed(f"{e}. Add --device with the number of the device, which its papers or its display name") from None
    for i in range(1, count + 1):
        obj = client.one(device, prop["object-list"], end(), i)[0]
        if obj.kind not in names:
            continue
        state = obj.kind in bacnet.STATES
        ask = [prop[x] for x in ("object-name", "present-value", "status-flags", "reliability", *([] if state else ["units"]))]
        found = client.several(obj, ask, end())
        name = found[prop["object-name"]]
        value, unit, wrong = None, "state" if state else "", ""
        try:
            raw = bacnet.the_one(found[prop["present-value"]], "value")
            value = raw.value if isinstance(raw, bacnet.Enum) else raw
            unit = unit if state else bacnet.unit_of(bacnet.the_one(found[prop["units"]], "unit"))
            bacnet.standing(found[prop["status-flags"]], found[prop["reliability"]])
        except PointFailed as e:
            wrong = str(e)
        yield f"{names[obj.kind]},{obj.number}", name[0] if isinstance(name, list) and name else "", value, unit, wrong
        limit -= 1
        if not limit:
            return


def readings(data: bytes, at: int) -> dict[str, float]:
    """The same registers in the ways that devices use most."""
    out = {}
    for kind, words in (("int16", "big"), ("uint16", "big"), ("int32", "big"), ("float32", "big"), ("float32", "little")):
        p = modbus.Point(table="input", address=0, type=kind, words=words)
        piece = data[2 * at:2 * (at + p.count)]
        try:
            out[f"{kind}{', words: little' if words == 'little' else ''}"] = modbus.decode(piece, p)[0]
        except (PointFailed, struct.error):
            pass
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m copilot.sensors.look", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    kinds = parser.add_subparsers(dest="kind", required=True)
    b = kinds.add_parser("bacnet")
    b.add_argument("host")
    b.add_argument("--network", type=int)
    b.add_argument("--station", type=lambda v: int(v) if v.isdigit() and int(v) < 255 else v)
    b.add_argument("--device", type=int, default=bacnet.ANY_DEVICE, help="its number, if it does not answer without")
    b.add_argument("--limit", type=int, default=200, help="points to show at most")
    m = kinds.add_parser("modbus")
    m.add_argument("host", nargs="?")
    m.add_argument("--serial")
    m.add_argument("--baud", type=int, default=9600)
    m.add_argument("--parity", default="N", choices=["N", "E", "O"])
    m.add_argument("--framing", default="tcp", choices=["tcp", "rtu"])
    m.add_argument("--unit", type=int, default=1)
    m.add_argument("--table", default="input", choices=["input", "holding", "coil", "discrete"])
    m.add_argument("--from", dest="first", type=int, default=0)
    m.add_argument("--count", type=int, default=10)
    for p in (b, m):
        p.add_argument("--port", type=int)
        p.add_argument("--wait", type=float, default=3.0, help="seconds for each answer")
    a = parser.parse_args(argv)
    port = {"port": a.port} if a.port else {}
    client = None
    try:
        if a.host:
            building_address(a.host, practice=a.host.startswith("127."))
        if a.kind == "bacnet":
            bus = bacnet.Bus(host=a.host, network=a.network, station=a.station, **port)
            client, n = bacnet.Client(bus.host, bus.port, bus.network, bus.station_bytes()), 0
            for obj, name, value, unit, wrong in bacnet_points(client, a.limit, a.wait, a.device):
                print(f"{obj:28} {'-' if value is None else value!s:>14.14} {unit:6} {name}{'   ! ' + wrong if wrong else ''}")
                n += 1
            print(f"{n} points. In the inventory: driver: bacnet, options: {{points: {{<channel>: {{object: \"analog-input,3\"}}}}}}")
            return 0
        bus = modbus.Bus(host=a.host, serial=a.serial, baud=a.baud, parity=a.parity, framing=a.framing, unit=a.unit, **port)
        bits = a.table in ("coil", "discrete")
        for i in range(a.first, min(a.first + a.count, 65536)):       # one by one, so a gap in the registers does not hide the rest
            wide = 1 if bits else min(2, 65536 - i)
            for size in range(wide, 0, -1):
                try:
                    client = client or modbus.Client(bus, a.wait)
                    data = client.read(a.table, i, size, time.monotonic() + a.wait)
                except PointFailed as e:
                    said = str(e)
                    continue
                said = str(data[0] & 1) if bits else "   ".join(f"{k}: {v:g}" for k, v in readings(data, 0).items())
                break
            print(f"{a.table} {i:<6} {said}")
        return 0
    except (OSError, ValueError, ImportError, PointFailed) as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1
    finally:
        if client:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
