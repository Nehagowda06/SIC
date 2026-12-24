"""One test or more for every flag."""

import pytest
from conftest import channel, gas_channel

from copilot.contracts import Flag, INVALIDATING, Quality, quality_of
from copilot.quality import ChannelValidator


def validator(cfg, **kw):
    return ChannelValidator(cfg, **{**dict(powered_at_s=0, burn_in_done=True, has_calibration=True), **kw})


def flags(v, value, t, error=None, clock_ok=True):
    return {f.flag for f in v.check(value, error, t, clock_ok)}


def feed(v, values, t0=100):
    return [flags(v, x, t0 + i) for i, x in enumerate(values)]


def test_a_good_reading_has_no_flags():
    assert flags(validator(channel()), 21.0, 100) == set()


def test_read_failed():
    assert flags(validator(channel()), None, 100, error="timeout") == {Flag.READ_FAILED}


@pytest.mark.parametrize("value, bad", [(-0.1, True), (0, False), (50, False), (50.1, True)])
def test_out_of_range(value, bad):
    assert (Flag.OUT_OF_RANGE in flags(validator(channel()), value, 100)) is bad


def test_spike():
    v = validator(channel())
    feed(v, [21.0, 21.1] * 6)
    assert Flag.SPIKE in flags(v, 35.0, 200)
    assert Flag.SPIKE not in flags(v, 21.1, 201)


def test_a_lasting_change_stops_being_a_spike():
    v = validator(channel())
    feed(v, [21.0, 21.1] * 6)
    seen = [Flag.SPIKE in f for f in feed(v, [30.0] * 12, t0=200)]
    assert seen[0] and not seen[-1]


def test_a_jump_smaller_than_the_accuracy_is_not_a_spike():
    v = validator(channel(accuracy=2.0))
    feed(v, [21.0] * 12)
    assert Flag.SPIKE not in flags(v, 22.5, 200)
    assert Flag.SPIKE in flags(v, 24.0, 201)


def test_stuck():
    v = validator(channel(stuck_after_s=60))
    assert flags(v, 21.0, 100) == set()
    assert flags(v, 21.0, 159) == set()
    assert flags(v, 21.0, 160) == {Flag.STUCK}
    assert flags(v, 21.1, 161) == set()


def test_stuck_is_off_unless_configured():
    v = validator(channel())
    flags(v, 21.0, 0)
    assert flags(v, 21.0, 1e6) == set()


def test_drift_candidate():
    v = validator(channel(spike=None, drift=dict(baseline_s=60, recent_s=30, threshold=2)))
    early = [flags(v, 20.0, t) for t in range(0, 70, 5)]
    late = [flags(v, 20.0 + (t - 70) * 0.05, t) for t in range(70, 200, 5)]
    assert not any(Flag.DRIFT_CANDIDATE in f for f in early)
    assert Flag.DRIFT_CANDIDATE in late[-1]


def test_warming_up_ends_by_itself():
    v = validator(gas_channel(warmup_s=30))
    assert Flag.WARMING_UP in flags(v, 1.0, 29)
    assert Flag.WARMING_UP not in flags(v, 1.0, 30)


def test_burn_in_must_be_recorded_not_just_waited_for():
    cfg = gas_channel(burn_in_s=172800)
    assert Flag.WARMING_UP in flags(validator(cfg, burn_in_done=False), 1.0, 1e6)
    assert Flag.WARMING_UP not in flags(validator(cfg, burn_in_done=True), 1.0, 1e6)


def test_uncalibrated():
    assert Flag.UNCALIBRATED in flags(validator(gas_channel(), has_calibration=False), 1.0, 100)
    assert Flag.UNCALIBRATED not in flags(validator(gas_channel(), has_calibration=True), 1.0, 100)


def test_clock_unsynced():
    assert flags(validator(channel()), 21.0, 100, clock_ok=False) == {Flag.CLOCK_UNSYNCED}


def test_effect_of_each_flag():
    for f in Flag:
        assert quality_of([f]) is (Quality.INVALID if f in INVALIDATING else Quality.DEGRADED)
    assert quality_of([]) is Quality.VALID
    assert quality_of([Flag.STUCK, Flag.SPIKE]) is Quality.INVALID
