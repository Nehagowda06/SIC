"""Practice devices on this machine, to try the drivers for Modbus and BACnet without a building.

  pip install -e ".[dev]"
  python lab/devices.py                then, in a second window:
  $env:COPILOT_HOMES_FILE = "homes.network.yaml"; python -m copilot.dev up --homes

They speak the real protocols, through two libraries that others wrote (pymodbus and bacpypes3), but every value is made up. The
drivers that read them, practice_modbus and practice_bacnet, label each reading as simulated.

  python -m copilot.sensors.look bacnet 127.0.0.1 --port 47810 --device 1200         what the controller offers

  python lab/devices.py --fault sensor       the controller reports a broken temperature sensor
  python lab/devices.py --fault by-hand      someone took the temperature out of service and typed in a number
"""

from __future__ import annotations

import argparse
import asyncio
import math
import time

MODBUS, BACNET = 15020, 47810


def swing(base: float, by: float, period_s: float) -> float:
    return base + by * math.sin(time.time() / period_s * 2 * math.pi)


def meter():
    """Unit 1: an electricity meter that sends floats. The counter is at register 342, as on some common meters."""
    from pymodbus.server import ModbusTcpServer
    from pymodbus.simulator import DataType, SimData, SimDevice

    start, float32 = time.time(), DataType.FLOAT32

    async def fresh(code, first, address, count, registers, values):
        from pymodbus.client.mixin import ModbusClientMixin as m
        for at, v in ((0, swing(231, 2, 300)), (12, 450.0), (342, 4821.3 + 0.45 * (time.time() - start) / 3600)):
            registers[at - first:at - first + 2] = m.convert_to_registers(v, m.DATATYPE.FLOAT32)

    data = [SimData(0, values=231.0, datatype=float32), SimData(12, values=450.0, datatype=float32), SimData(342, values=4821.3, datatype=float32)]
    return ModbusTcpServer(SimDevice(1, data, action=fresh), address=("127.0.0.1", MODBUS))


def controller(fault: str | None):
    """A room controller. Its temperature is in Fahrenheit, so the driver has to convert it."""
    from bacpypes3.app import Application
    from bacpypes3.basetypes import Reliability, StatusFlags
    from bacpypes3.local.analog import AnalogInputObject
    from bacpypes3.local.binary import BinaryInputObject
    from bacpypes3.local.device import DeviceObject
    from bacpypes3.local.networkport import NetworkPortObject

    flags = StatusFlags([0, int(fault == "sensor"), 0, int(fault == "by-hand")])
    temp = AnalogInputObject(objectIdentifier="analog-input,1", objectName="ROOM-TEMP", units="degreesFahrenheit", presentValue=75.0,
                             statusFlags=flags, outOfService=fault == "by-hand",
                             reliability=Reliability("openLoop" if fault == "sensor" else "noFaultDetected"))
    rh = AnalogInputObject(objectIdentifier="analog-input,2", objectName="ROOM-RH", units="percentRelativeHumidity", presentValue=52.0)
    co2 = AnalogInputObject(objectIdentifier="analog-input,3", objectName="ROOM-CO2", units="partsPerMillion", presentValue=640.0)
    fan = BinaryInputObject(objectIdentifier="binary-input,1", objectName="FAN-RUNS", presentValue="active")
    app = Application.from_object_list([
        DeviceObject(objectIdentifier="device,1200", objectName="Practice room controller", vendorIdentifier=999),
        NetworkPortObject(f"127.0.0.1/24:{BACNET}", objectIdentifier="network-port,1", objectName="NetworkPort-1"), temp, rh, co2, fan])

    def move():
        temp.presentValue = 68.0 if fault == "by-hand" else swing(75.4, 0.9, 1200)
        rh.presentValue, co2.presentValue = swing(52, 3, 1500), swing(640, 60, 1800)
    return app, move


async def ready(app) -> None:
    """bacpypes3 0.2.2 takes every message on Windows for one to all devices, and ignores it. This puts that right."""
    for layer in app.link_layers.values():
        await layer.server.ready()
        layer.server.local_protocol.destination = None


async def main(fault: str | None) -> None:
    server, (app, move) = meter(), controller(fault)
    await server.listen()
    await ready(app)
    print(f"Practice devices are running: Modbus meter on 127.0.0.1:{MODBUS}, BACnet controller on 127.0.0.1:{BACNET}. "
          "All values are made up. Ctrl+C stops them.", flush=True)
    try:
        while True:
            move()
            await asyncio.sleep(1)
    finally:
        await server.shutdown()
        app.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fault", choices=["sensor", "by-hand"])
    try:
        asyncio.run(main(parser.parse_args().fault))
    except KeyboardInterrupt:
        pass
