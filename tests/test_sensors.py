import pytest

from copilot.contracts import DeviceConfig, Origin, RawReading
from copilot.sensors import registry
from copilot.sensors.drivers import gpio_digital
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
