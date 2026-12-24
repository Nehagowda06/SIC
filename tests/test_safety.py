"""The safety path on its own. Rules 2 to 5 of DESIGN.md section 3."""

from conftest import gas_channel

from copilot.edge.safety import GAS, UNAVAILABLE, HazardMonitor, hazard_text, unavailable_text


class Rig:
    def __init__(self, **kw):
        self.m = HazardMonitor(gas_channel(**kw))
        self.t = 0.0

    def read(self, *values, warming=False, step=1.0):
        out = []
        for v in values:
            self.t += step
            out += self.m.on_reading(v, int(self.t * 1e9), warming)[1]
        return [(c.kind, c.action) for c in out]

    def tick(self, seconds):
        self.t += seconds
        return [(c.kind, c.action) for c in self.m.on_tick(int(self.t * 1e9))]


RAISE, END = (GAS, "raise"), (GAS, "end")


def test_three_of_the_last_five_raise_the_alert():
    r = Rig()
    assert RAISE not in r.read(1.0, 0.5, 1.0, 0.5)
    assert RAISE in r.read(0.5)


def test_one_bad_reading_does_not():
    r = Rig()
    assert RAISE not in r.read(1.0, 1.0, 0.1, 1.0, 1.0, 1.0)


def test_failed_reads_between_do_not_hide_it():
    r = Rig()
    assert RAISE in r.read(0.5, None, 0.5, None, 0.5)


def test_out_of_range_readings_still_count():
    assert RAISE in Rig().read(0.0, 0.0, 0.0)     # below the 0.1 the sensor is rated for


def test_alert_is_raised_once():
    r = Rig()
    assert (r.read(*[0.4] * 20)).count(RAISE) == 1


def test_clears_only_after_a_quiet_minute():
    r = Rig()
    r.read(0.4, 0.4, 0.4)
    assert END not in r.read(*[1.0] * 60)
    assert END in r.read(*[1.0] * 5)
    assert not r.m.gas_active


def test_readings_between_the_two_thresholds_are_not_quiet():
    r = Rig()
    r.read(0.4, 0.4, 0.4)
    assert END not in r.read(*[0.7] * 200)


def test_silence_does_not_count_as_quiet():
    r = Rig()
    r.read(0.4, 0.4, 0.4)
    r.read(*[1.0] * 30)
    r.t += 100                                    # the sensor vanishes, then comes back
    assert END not in r.read(*[1.0] * 30)


def test_monitoring_is_unavailable_until_the_first_reading():
    r = Rig()
    assert r.tick(0.1) == [(UNAVAILABLE, "raise")]
    assert (UNAVAILABLE, "end") in r.read(1.0)


def test_a_lost_sensor_is_reported():
    r = Rig()
    r.read(1.0)
    assert r.tick(4) == []
    assert r.tick(2) == [(UNAVAILABLE, "raise")]
    assert r.tick(1) == []                        # said once


def test_warm_up_is_unavailable_and_does_not_alarm():
    r = Rig()
    got = r.read(0.3, 0.3, 0.3, 0.3, warming=True)
    assert got == [(UNAVAILABLE, "raise")]
    assert RAISE in r.read(0.3, 0.3, 0.3)         # still reacting once warm, so it is real


def test_fixed_text_says_what_it_must():
    text = hazard_text("Kitchen", "112")
    for part in ("Gas type unknown", "Do not operate any switches", "Open doors and windows", "leave", "call 112"):
        assert part in text
    assert "cannot tell you" in unavailable_text("Kitchen")
    for word in ("safe.", "all clear", "no gas", "methane", "CO "):
        assert word not in text
