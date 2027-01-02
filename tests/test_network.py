"""Modbus and BACnet: they can only read, only inside the building, and a doubtful answer is never a reading."""

import re
import struct

import pytest
from conftest import CONFIG, ROOT, History
from fastapi.testclient import TestClient
from test_engineer import CODE

from copilot.api import engineer
from copilot.api.app import create_app, create_building
from copilot.contracts import BuildingConfig, DeviceConfig, FlagDetail, Origin
from copilot.policy import load_building, load_inventory
from copilot.sensors import look, network, registry
from copilot.sensors.drivers import bacnet, modbus
from copilot.store import home_db

pytest.importorskip("pymodbus")
pytest.importorskip("bacpypes3")
from eval.network import Loop, Tally, bacnet_device, modbus_device  # noqa: E402

FLOAT = {"table": "input", "address": 0, "type": "float32"}


def device(driver="modbus", bus=None, point=None, unit="kWh", **channel):
    return DeviceConfig.model_validate({
        "device_id": "d", "model": "X", "driver": driver, "zone_id": "z", "interval_s": 1,
        "bus": bus or {"host": "192.168.1.50"}, "options": {"points": {"a": point or (FLOAT if "modbus" in driver else {"object": "analog-input,1"})}},
        "channels": [{"channel_id": "a", "measurand": "electricity_used", "unit": unit, "range": [0, 1e6], "resolution": 0.1, "may_claim": ["electricity_used"], **channel}]})


# ---------------------------------------------------------------- they only read

def test_no_command_that_writes_is_in_the_drivers():
    assert set(modbus.READ.values()) == {1, 2, 3, 4} and set(bacnet.READ.values()) == {12, 14}
    for table in modbus.READ:
        assert modbus.request(table, 5, 2)[0] in (1, 2, 3, 4)
    for kind in bacnet.READ:
        apdu = bacnet.question(1, kind, bacnet.ObjectId(0, 3), [85])
        assert apdu[0] == 0 and apdu[3] in (12, 14)
    with pytest.raises(KeyError):
        modbus.request("write", 0, 1)
    with pytest.raises(KeyError):
        bacnet.question(1, "write", bacnet.ObjectId(0, 3), [85])
    # Each file sends from one place only, and that place builds its message with the functions above.
    for module, sends in ((modbus, 2), (bacnet, 1)):
        text = open(module.__file__, encoding="utf-8").read()
        assert len(re.findall(r"\.send\(", text)) == sends and len(re.findall(r"sendto|sendall|\.write\(", text)) == (2 if module is modbus else 0)
    assert "driver: modbus" not in (ROOT / "src/copilot/controls/__init__.py").read_text(encoding="utf-8")
    assert not [p.name for p in (ROOT / "src/copilot/controls").glob("*.py") if re.search("modbus|bacnet", p.name)]


@pytest.mark.parametrize("host", ["8.8.8.8", "meter.example.com", "0.0.0.0", "224.0.0.1", "255.255.255.255", "127.0.0.1"])
@pytest.mark.parametrize("driver", ["modbus", "bacnet"])
def test_only_addresses_in_the_building(driver, host):
    with pytest.raises(ValueError):
        registry.create(device(driver, {"host": host}, unit="kWh"))


def test_a_practice_device_can_never_pass_for_a_real_one():
    for driver in ("practice_modbus", "practice_bacnet"):
        assert registry.origin_of(driver) is Origin.SIM and not registry.can_be_moved(driver)
        registry.create(device(driver, {"host": "127.0.0.1"}))
        with pytest.raises(ValueError):
            registry.create(device(driver, {"host": "192.168.1.50"}))
    with pytest.raises(ValueError):
        registry.create(device("practice_modbus", {"serial": "/dev/ttyUSB0"}))
    assert registry.origin_of("modbus") is registry.origin_of("bacnet") is Origin.LIVE


def test_a_gas_sensor_never_comes_over_a_network():
    gas = dict(hazard=True, alarm={"direction": "above", "trigger": 50, "clear": 20})
    for driver in ("modbus", "bacnet"):
        with pytest.raises(ValueError, match="wired"):
            registry.create(device(driver, **gas))


@pytest.mark.parametrize("point", [{"table": "input"}, FLOAT | {"scale": 0}, FLOAT | {"address": 65535}, FLOAT | {"address": -1}, FLOAT | {"typ": "int16"}])
def test_a_wrong_modbus_point_stops_at_once(point):
    with pytest.raises(ValueError):
        registry.create(device(point=point))


@pytest.mark.parametrize("point", [{"object": "analog-input"}, {"object": "device,3"}, {"object": "binary-input,1"}, {"object": "analog-input,1", "unit": "stone"}])
def test_a_wrong_bacnet_point_stops_at_once(point):
    with pytest.raises(ValueError):
        registry.create(device("bacnet", point=point))


# ---------------------------------------------------------------- Modbus

@pytest.mark.parametrize("kind, words, data, value", [
    ("int16", "big", "ff38", -200), ("uint16", "big", "ff38", 65336), ("int32", "big", "fffffffe", -2), ("float32", "big", "41a80000", 21.0),
    ("float32", "little", "000041a8", 21.0), ("uint32", "little", "00010000", 1), ("float64", "big", "4035000000000000", 21.0)])
def test_modbus_numbers(kind, words, data, value):
    assert modbus.decode(bytes.fromhex(data), modbus.Point(table="input", address=0, type=kind, words=words)) == (value, value)


def test_modbus_scale_and_missing_values():
    p = modbus.Point(table="input", address=0, type="int16", scale=0.1, missing=[32767])
    assert modbus.decode(b"\x00\xd5", p) == (21.3, 213)
    for data, point in ((b"\x7f\xff", p), (struct.pack(">f", float("nan")), modbus.Point(**FLOAT))):
        with pytest.raises(network.PointFailed, match="no value"):
            modbus.decode(data, point)


def test_modbus_refuses_every_answer_that_does_not_fit():
    assert modbus.answer(b"\x04\x02\x00\x07", "input", 1) == b"\x00\x07"
    with pytest.raises(network.PointFailed, match="no such register"):
        modbus.answer(b"\x84\x02", "input", 1)
    with pytest.raises(ConnectionError):                       # nobody behind the converter: the device is silent, not the point
        modbus.answer(b"\x84\x0b", "input", 1)
    for wrong in (b"", b"\x04", b"\x03\x02\x00\x07", b"\x04\x04\x00\x07\x00\x07", b"\x04\x02\x00", b"\x83\x02"):
        with pytest.raises(modbus.Garbled):
            modbus.answer(wrong, "input", 1)


class DoubledLine:
    """A serial line on which one answer comes twice, and the second one always just after the line was cleared: the worst moment."""

    def __init__(self, doubled):
        self.doubled, self.asked, self.buffer, self.waiting = doubled, 0, b"", b""

    def forget(self):
        found, self.buffer = self.buffer, b""
        return found

    def send(self, data):
        self.buffer += self.waiting
        self.waiting, register = b"", int.from_bytes(data[2:4], "big")
        reply = data[:2] + b"\x02" + struct.pack(">H", 100 + register)
        reply += modbus.crc(reply)
        self.buffer += reply
        if self.asked == self.doubled:
            self.waiting = reply
        self.asked += 1

    def receive(self, n, left):
        out, self.buffer = self.buffer[:n], self.buffer[n:]
        return out

    def close(self):
        pass


@pytest.mark.parametrize("doubled", [None, 0, 1, 2, 3])
@pytest.mark.parametrize("clears", [True, False])
def test_an_answer_that_comes_twice_never_becomes_the_value_of_another_register(doubled, clears):
    config = device(bus={"host": "192.168.1.50", "framing": "rtu"}, point={"table": "input", "address": 1})
    more = [config.channels[0].model_copy(update={"channel_id": c}) for c in "bc"]
    config = config.model_copy(update={"channels": [*config.channels, *more],
                                       "options": {"points": {c: {"table": "input", "address": i + 1} for i, c in enumerate("abc")}}})
    driver = registry.create(config)
    client = modbus.Client.__new__(modbus.Client)
    client._bus, client._now, client._number, client._last, client._line = driver.bus, driver._now, 0, None, DoubledLine(doubled)
    if not clears:                                             # the surplus message is still on its way each time the line is cleared
        client._line.forget = lambda: b""
    driver._client = client
    if doubled in (None, 3):                                   # 3 is the control question: the readings before it are in step
        assert [r.value for r in driver.read()] == [101, 102, 103]
    else:
        with pytest.raises(OSError):
            driver.read()


def test_noise_on_a_serial_line_is_no_message():
    assert not modbus.holds_a_message(b"") and not modbus.holds_a_message(b"\x00") and not modbus.holds_a_message(b"\xff\x00\xff")
    whole = b"\x01\x04\x02\x00\x07" + modbus.crc(b"\x01\x04\x02\x00\x07")
    assert modbus.holds_a_message(whole) and modbus.holds_a_message(whole + whole)


def test_a_scale_that_makes_a_number_endless_gives_no_value():
    with pytest.raises(network.PointFailed, match="far too large"):
        modbus.decode(struct.pack(">d", 1e308), modbus.Point(table="input", address=0, type="float64", scale=100))


def test_the_check_sum_is_that_of_the_standard():
    assert modbus.crc(bytes.fromhex("02 07")) == bytes.fromhex("41 12")       # the example in the Modbus guide for serial lines


# ---------------------------------------------------------------- BACnet

ANSWER = bytes.fromhex("0c00000003 1955 3e 4441a80000 3f")


def test_bacnet_reads_a_plain_answer_and_refuses_a_cut_one():
    assert bacnet.one_property(ANSWER) == (bacnet.ObjectId(0, 3), 85, None, [21.0])
    for n in range(len(ANSWER)):
        with pytest.raises(bacnet.Garbled):
            bacnet.one_property(ANSWER[:n])


def test_noise_never_does_more_than_fail():
    import random
    rng = random.Random(1)
    for _ in range(20000):
        data = bytearray(rng.choice([ANSWER, rng.randbytes(rng.randrange(40)), b"\x0c\x00\x00\x00\x03\x1e" + rng.randbytes(12)]))
        for _ in range(rng.randrange(4)):
            if data:
                data[rng.randrange(len(data))] = rng.randrange(256)
        for read in (bacnet.one_property, bacnet.many_properties, lambda d: bacnet.body(b"\x50\x01\x0c" + d, "property")):
            try:
                read(bytes(data))
            except (bacnet.Garbled, bacnet.BacnetError):
                pass


def test_the_other_library_understands_our_question_to_a_device_behind_a_router():
    from bacpypes3.npdu import NPDU
    from bacpypes3.pdu import PDU, RemoteStation
    packet = bacnet.wrap(bacnet.question(9, "property", bacnet.ObjectId(0, 3), [85]), 5, b"\x0c")
    sent = NPDU.decode(PDU(packet[4:]))
    assert sent.npduDADR == RemoteStation(5, 12) and sent.npduHopCount == 255
    back = b"\x01\x08" + struct.pack(">HB", 5, 1) + b"\x0c" + b"\x30\x09\x0c" + ANSWER
    assert bacnet.unwrap(struct.pack(">BBH", 0x81, 0x0A, 4 + len(back)) + back) == (b"\x30\x09\x0c" + ANSWER, 5, b"\x0c")


@pytest.mark.parametrize("flags, why", [((0, 1, 0, 0), "fault of this point: open circuit"), ((0, 0, 1, 0), "by hand"), ((0, 0, 0, 1), "typed in")])
def test_what_the_controller_says_about_a_point_counts_more_than_its_number(flags, why):
    with pytest.raises(network.PointFailed, match=why):
        bacnet.standing([tuple(map(bool, flags))], [bacnet.Enum(4)])
    bacnet.standing([(True, False, False, False)], [bacnet.Enum(0)])          # an alarm at the controller is no doubt about the value


@pytest.mark.parametrize("error, kind", [
    ("TimeoutError: the device does not answer", None), ("no answer within 7 s", None), ("the device says that it has no value (it sent 32767)", "fault"),
    ("the controller reports a fault of this point: open circuit", "fault"), ("the point is overridden by hand at the controller", "by_hand"),
    ("the point is out of service at the controller, so its number may have been typed in", "by_hand"),
    ("the device counts in K, but the channel is in pct", "setup"), ("the device has no such object", "setup")])
def test_errors_are_sorted_by_who_can_repair_them(error, kind):
    assert network.what_it_said(error) == kind


def test_a_device_that_is_gone_is_told_in_plain_words():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    driver = registry.create(device("practice_modbus", {"host": "127.0.0.1", "port": port}))
    with pytest.raises(OSError, match="^(nothing at this address accepts our questions|the device does not answer)$"):
        driver.open()


# ---------------------------------------------------------------- whole conversations with devices that others programmed

@pytest.mark.parametrize("run, seeds", [(modbus_device, (0, 1, 2)), (bacnet_device, (0, 3))])
def test_no_wrong_value_from_any_device_on_any_network(run, seeds):
    tally, loop = Tally(), Loop()
    try:
        commands = sum((run(tally, loop, seed, 2) for seed in seeds), start=type(tally.c)())
    finally:
        loop.stop()
    assert not tally.bad and not [k for k in tally.c if "WRONG" in k]
    assert not tally.c["good network: no value"] and not tally.c["good network: no answer"] and tally.c["good network: right"] >= 20
    assert set(commands) <= {"modbus 1", "modbus 2", "modbus 3", "modbus 4", "bacnet 12", "bacnet 14"}


def test_the_tool_to_look_at_a_device_refuses_the_internet(capsys):
    assert look.main(["bacnet", "8.8.8.8"]) == 1
    assert "inside a building" in capsys.readouterr().err


# ---------------------------------------------------------------- in the app

@pytest.fixture
def house(policy, clock, tmp_path, monkeypatch):
    monkeypatch.setenv("COPILOT_HOMES_FILE", "homes.network.yaml")
    config = load_building(CONFIG)
    config = BuildingConfig(name="Test house", homes={"flat-102": config.homes["flat-102"]})
    store = History(home_db("flat-102", tmp_path), load_inventory(CONFIG / config.homes["flat-102"].inventory, policy.lexicon), clock)
    building = create_building(config, policy, [], tmp_path, clock)
    yield building, store
    store.store.close()
    building.close()


def fill(store, **errors):
    """A reading for each channel, or the error of the device."""
    store.beat()
    for c in store.inv.channels:
        value = {"air_temperature": 24.0, "relative_humidity": 50.0, "co2": 640.0, "electricity_used": 4821.0}.get(c.measurand, 1.0)
        error = errors.get(c.channel_id.replace(".", "_"))
        store.store.add_observation(
            channel_id=c.channel_id, zone_id=store.inv.device_of(c.channel_id).zone_id, value=None if error else value, raw=None, unit=c.unit, error=error,
            ts_utc=store.clock.utc(), mono_ns=store.clock.mono_ns(), boot_id=store.clock.boot_id, clock_synced=True, origin=Origin.SIM, session_id="s1",
            inventory_hash=store.hash, flags=[FlagDetail(flag="READ_FAILED", detail=error)] if error else [], validator_version="t")


def test_a_silent_device_is_one_fault_and_a_refused_point_names_the_reason(house, clock):
    building, store = house
    silent = "TimeoutError: the device does not answer"
    fill(store, studio_temp=silent, studio_rh=silent, studio_co2=silent, studio_kwh="the device has no such register")
    faults = [f for f in engineer.faults(building.homes["flat-102"]) if f["kind"].startswith("network")]
    assert sorted(f["kind"] for f in faults) == ["network_point", "network_silent"]
    assert {f["detail"] for f in faults} == {"The device does not answer.", "The device has no such register."}
    clock.now_s += 5
    fill(store, studio_temp="the controller reports a fault of this point: open circuit")
    faults = [f for f in engineer.faults(building.homes["flat-102"]) if f["kind"].startswith("network")]
    assert [(f["kind"], f["detail"]) for f in faults] == [("network_point", "The controller reports a fault of this point: open circuit.")]


@pytest.mark.parametrize("error, cause", [("the controller reports a fault of this point: open circuit", "sensor_there"),
                                          ("the point is overridden by hand at the controller", "by_hand"),
                                          ("the device counts in K, but the channel is in degC", "wrong_entry")])
def test_the_work_order_takes_the_word_of_the_device(house, clock, error, cause):
    from copilot.api.work import Caretaker

    building, store = house
    keeper = Caretaker(building)
    for i in range(30):
        clock.now_s += 5
        fill(store, **({"studio_temp": error} if i > 15 else {}))
    keeper.look()
    keeper.look()
    order = next(o for o in keeper.page()["homes"][0]["orders"] if o["kind"] == "network_point")
    assert order["state"] == "proposed" and order["found"]["verdict"] == "likely" and order["found"]["causes"][0]["cause"] == cause


def test_values_of_devices_cannot_be_changed_from_the_demo(house, policy):
    building, store = house
    fill(store)
    assert building.homes["flat-102"].base.simulated() and not building.homes["flat-102"].base.can_be_tried()
    web = TestClient(create_app(building, policy, passcode=CODE))
    web.post("/api/session", json={"passcode": CODE})
    assert web.get("/api/state?home=flat-102").json()["origin"] == "sim"
