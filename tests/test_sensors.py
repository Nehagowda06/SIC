import pytest

from copilot.contracts import DeviceConfig, Origin, RawReading
from copilot.sensors import registry
from copilot.sensors.drivers import dht, gpio_digital
from copilot.sensors.replay import Driver as Replay
from copilot.sensors.sim import Driver as Sim


def device(driver, options=None, bus=None, channels=("a",)):
    return DeviceConfig.model_validate(dict(
        device_id="d", model="X", driver=driver, zone_id="z", interval_s=1, options=options or {}, bus=bus or {},
        channels=[dict(channel_id=c, measurand="air_temperature", unit="degC", range=[0, 50], resolution=0.1,
                       may_claim=["air_temperature"]) for c in channels]))


class T:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def sim():
    t = T()
    return Sim(device("sim", {"signals": {"a": {"base": 20}}}), now=t, sleep=lambda s: setattr(t, "now", t.now + s)), t


def value(d):
    return d.read()[0].value


def test_a_failed_reading_must_say_why():
    with pytest.raises(ValueError):
        RawReading(channel_id="a", value=None)


def test_sim_step_and_recovery(sim):
    d, t = sim
    d.inject("a", "step", 30, 10)
    assert value(d) == 30
    t.now = 11
    assert value(d) == 20


def test_sim_ramp_rises_holds_and_recovers(sim):
    d, t = sim
    d.inject("a", "ramp", 6, 60)
    seen = []
    for t.now in (0, 15, 30, 50, 75, 95):
        seen.append(value(d))
    assert seen == [20, 23, 26, 26, 23, 20]


def test_sim_spike_happens_once(sim):
    d, _ = sim
    d.inject("a", "spike", 15, 5)
    assert [value(d), value(d)] == [35, 20]


def test_sim_dropout_stuck_and_hang(sim):
    d, t = sim
    d.inject("a", "dropout", None, 5)
    assert d.read()[0].error == "simulated read failure"
    t.now = 6
    d.inject("a", "hang", None, 40)
    d.read()
    assert t.now == 46


@pytest.mark.parametrize("kind, val", [("explode", 1), ("step", None)])
def test_sim_refuses_nonsense(sim, kind, val):
    with pytest.raises(ValueError):
        sim[0].inject("a", kind, val, 5)


def test_replay_keeps_gaps(tmp_path):
    f = tmp_path / "s.csv"
    f.write_text("t_s,channel_id,value,raw,error\n0,a,20.5,,\n1,a,,,bus error\n5,a,21,,\n", encoding="utf-8")
    t = T()
    d = Replay(device("replay", {"path": str(f)}), now=t)
    d.open()
    got = []
    for t.now in (0, 1, 2, 5, 9):
        r = d.read()[0]
        got.append(r.value if r.value is not None else r.error)
    assert got == [20.5, "bus error", "no reading in the recording", 21, "recording ended"]
    assert registry.origin_of("replay") is Origin.REPLAY


def test_gpio_decode():
    assert [gpio_digital.decode(level, high) for level, high in [(1, True), (0, True), (1, False), (0, False)]] == [1, 0, 0, 1]


def test_gpio_driver_on_a_mock_pin(monkeypatch):
    gpiozero = pytest.importorskip("gpiozero")
    from gpiozero.pins.mock import MockFactory

    factory = MockFactory()
    monkeypatch.setattr(gpiozero.Device, "pin_factory", factory)
    # An MQ board pulls its DO pin low when it signals.
    d = registry.create(device("gpio_digital", {"active_high": False}, {"type": "gpio", "pin": 17}))
    d.open()
    factory.pin(17).drive_high()
    assert value(d) == 0
    factory.pin(17).drive_low()
    assert value(d) == 1
    d.close()


@pytest.mark.parametrize("active_high", [True, False])
def test_the_buzzer_sounds_on_either_kind_of_board_and_stops(monkeypatch, active_high):
    gpiozero = pytest.importorskip("gpiozero")
    from gpiozero.pins.mock import MockFactory
    from copilot.contracts import OutputConfig
    from copilot.edge.outputs import _build

    factory = MockFactory()
    monkeypatch.setattr(gpiozero.Device, "pin_factory", factory)
    buzzer = _build(OutputConfig(kind="gpio_buzzer", pin=27, active_high=active_high))
    level = lambda: bool(factory.pin(27).state)
    assert level() != active_high            # silent from the start
    buzzer.alarm("x")
    seen = {level() for _ in range(20) if not __import__("time").sleep(0.05)}
    assert active_high in seen
    buzzer.quiet()
    assert level() != active_high
    buzzer.close()


# ---------------------------------------------------------------------- DHT11 through the kernel

def iio(root, n, name, temp="31700", rh="62000"):
    folder = root / f"iio:device{n}".replace(":", "_" if __import__("sys").platform == "win32" else ":")
    folder.mkdir()
    for file, text in (("name", name), ("in_temp_input", temp), ("in_humidityrelative_input", rh)):
        (folder / file).write_text(text + "\n", encoding="utf-8")
    return folder


def dht11(path=None, pin=4):
    return dht.Driver(DeviceConfig.model_validate(dict(
        device_id="d", model="DHT11", driver="dht", zone_id="z", interval_s=3, bus={"type": "gpio", "pin": pin},
        options={"path": str(path)} if path else {}, channels=[
            dict(channel_id="t", measurand="air_temperature", unit="degC", range=[0, 50], resolution=1, may_claim=["air_temperature"]),
            dict(channel_id="h", measurand="relative_humidity", unit="pct", range=[20, 90], resolution=1, may_claim=["relative_humidity"])])))


def test_dht_decodes_what_the_kernel_writes(tmp_path):
    d = dht11(iio(tmp_path, 0, "dht11@4"))
    d.open()
    assert [(r.channel_id, r.value, r.raw) for r in d.read()] == [("t", 31.7, 31700), ("h", 62.0, 62000)]


def test_a_failed_dht_message_is_reported_and_never_replaced_by_the_last_one(tmp_path):
    folder = iio(tmp_path, 0, "dht11@4")
    d = dht11(folder)
    d.open()
    d.read()
    (folder / "in_temp_input").unlink()                # the kernel answers with an error in the same way
    failed = d.read()
    assert [r.value for r in failed] == [None, None]
    assert all("no valid message" in r.error for r in failed)


def test_dht_is_found_by_its_pin(tmp_path, monkeypatch):
    monkeypatch.setattr(dht.Path, "glob", lambda self, _: self.iterdir())
    right = iio(tmp_path, 1, "dht11@11")
    iio(tmp_path, 0, "cpu_thermal")
    assert dht.find(tmp_path, 17) == right
    with pytest.raises(OSError, match="inventory says pin 4"):
        dht.find(tmp_path, 4)


def test_a_missing_overlay_says_what_to_do(tmp_path):
    with pytest.raises(OSError, match="dtoverlay=dht11,gpiopin=4"):
        dht.find(tmp_path, 4)


def test_a_simulated_room_moves_to_a_chosen_value_and_back():
    from copilot.sensors.sim import GLIDE_S, Driver
    t = [0.0]
    d = Driver(DeviceConfig(device_id="x", model="sim", driver="sim", zone_id="z", interval_s=1,
                            options={"signals": {"c": {"base": 24.0}}},
                            channels=[dict(channel_id="c", measurand="air_temperature", unit="degC", range=[-20, 60],
                                           resolution=0.1, calibration="factory", may_claim=["air_temperature"])]),
               now=lambda: t[0])
    value = lambda: d.read()[0].value  # noqa: E731
    d.inject("c", "hold", 34.0, 600)
    t[0] = GLIDE_S / 2
    assert value() == 29.0                 # a room does not jump, and a jump would be flagged as a spike
    t[0] = GLIDE_S
    d.push("c", -0.1)                      # the air conditioner still works against it
    value(); t[0] += 20  # noqa: E702
    assert value() == 32.0
    d.push("c", 0.0)
    d.inject("c", "release", None, 600)
    t[0] += GLIDE_S
    assert value() == 24.0
