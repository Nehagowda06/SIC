"""Auto: the tenant's standing yes. It keeps a room in their own range, and stops for doubt, for a hand and for gas."""

import pytest
from test_collector import climate, edge, gas, spy  # noqa: F401  (fixtures and helpers)

import copilot.store.repository as repository
from copilot.contracts import ControlConfig, SwitchConfig
from copilot.edge.auto import DOUBT, NOTHING, STOPPED, Auto, Reading
from copilot.quality.doubt import Doubt
from copilot.store import ApiStore

AC = ControlConfig(control_id="ac", zone_id="z", driver="sim", channel_id="t", can=["cool"], min_c=18, max_c=30)
FAN = SwitchConfig(switch_id="ex", zone_id="z", label="exhaust fan", kind="exhaust_fan", driver="sim_switch")
AIR = SwitchConfig(switch_id="air", zone_id="z", label="fresh air fan", kind="fresh_air_fan", driver="sim_switch")


@pytest.fixture
def likes(policy):
    return policy.default_profile.model_copy(update=dict(temp_min_c=22, temp_max_c=26, rh_min_pct=40, rh_max_pct=60, co2_max_ppm=1000))


def test_it_aims_for_the_middle_and_rests_there(likes):
    a = Auto()
    assert a.temperature(AC, Reading(26.0), likes) == (None, None)            # inside the range: nothing to do
    target, why = a.temperature(AC, Reading(27.0), likes)
    assert target == 24 and "warmer than the range you like" in why
    assert a.temperature(AC, Reading(25.0), likes)[0] == 24                   # goes on past the edge...
    assert a.temperature(AC, Reading(24.0), likes)[0] is None                 # ...to the middle
    assert a.temperature(AC, Reading(25.5), likes)[0] is None                 # and does not start again before the edge
    assert a.temperature(AC, Reading(20.0), likes)[0] is None                 # it can only cool


def test_each_fan_follows_its_own_quantity(likes):
    a = Auto()
    assert [a.switch(FAN, Reading(v), likes)[0] for v in (60, 61, 55, 50, 55)] == [False, True, True, False, False]
    assert [a.switch(AIR, Reading(v), likes)[0] for v in (990, 1010, 900, 800, 900)] == [False, True, True, False, False]


def test_it_waits_when_it_cannot_trust_the_reading(likes):
    a = Auto()
    a.temperature(AC, Reading(28.0), likes)
    assert a.temperature(AC, Reading(None, doubted=True), likes) == (None, DOUBT)
    assert a.temperature(AC, Reading(25.0), likes)[0] == 24                   # and then goes on
    assert a.switch(FAN, Reading(None), likes) == (False, NOTHING)


def test_in_doubt_it_acts_only_when_the_whole_likely_range_is_on_the_wrong_side(likes):
    a = Auto()
    assert a.temperature(AC, Reading(None, True, 25.0, 31.0), likes) == (None, DOUBT)
    target, why = a.temperature(AC, Reading(None, True, 28.0, 32.0), likes)
    assert target == 24 and "not sure of the exact value" in why
    assert a.temperature(AC, Reading(None, True, 23.0, 27.0), likes) == (None, DOUBT)         # it may be cool enough already
    heat = AC.model_copy(update=dict(can=["cool", "heat"]))
    assert [Auto().temperature(heat, Reading(None, True, *r), likes)[0] for r in ((15, 20), (15, 23), (20, 28))] == [24, None, None]


def test_a_likely_reading_is_tried_and_dropped_when_the_room_does_not_follow(likes):
    a, hot = Auto(), Reading(None, True, 24.0, 31.0, 27.5, 27.5)
    assert Auto().temperature(AC, Reading(None, True, 24.0, 31.0, None, 27.5), likes) == (None, DOUBT)        # too doubtful to start
    assert a.temperature(AC, hot, likes)[0] == 24
    assert a.temperature(AC, Reading(None, True, 24.0, 31.0, None, 27.5), likes)[0] == 24                      # but not to go on
    assert a.temperature(AC, hot, likes, follows=False) == (None, STOPPED)
    assert a.temperature(AC, hot, likes) == (None, STOPPED)                    # and it does not start again by itself...
    assert a.temperature(AC, Reading(30.0), likes)[0] == 24                    # ...until the reading can be trusted


# ------------------------------------------------------------- inside the edge process

def test_off_until_the_tenant_turns_it_on(edge, clock, db):  # noqa: F811
    climate(edge, clock, 29.0, 50.0)
    edge.climate.step(edge.store)
    assert edge.store.climate()["living"]["doing"] == "off"
    with ApiStore(db) as s:
        s.set_auto(True)
    edge.climate.step(edge.store)
    now, p = edge.store.climate()["living"], edge.policy.default_profile
    assert now["doing"] == "cooling" and now["target_c"] == (p.temp_min_c + p.temp_max_c) / 2 and now["reason"].startswith("Auto")
    with ApiStore(db) as s:
        assert s.targets()["living"] == now["target_c"] and s.setpoints() == {}       # what a person asked for stays theirs
        s.set_auto(False)
    edge.climate.step(edge.store)
    assert edge.store.climate()["living"]["doing"] == "off"


def test_a_hand_counts_more_for_two_hours(edge, clock, db, monkeypatch):  # noqa: F811
    climate(edge, clock, 29.0, 50.0)
    with ApiStore(db) as s:
        s.add_setpoint("living", 19)          # before Auto: no longer counts
        s.set_auto(True)
        edge.climate.step(edge.store)
        assert edge.store.climate()["living"]["target_c"] != 19
        s.db.execute("UPDATE auto_mode SET ts_utc = '2026-01-01T00:00:00.000+00:00'")
        s.add_setpoint("living", 28)
        edge.climate.step(edge.store)
        assert edge.store.climate()["living"]["target_c"] == 28 and s.by_hand() == {"living"}
        monkeypatch.setattr(repository, "utc_now", lambda: "2099-01-01T00:00:00.000+00:00")
        edge.climate.step(edge.store)
        assert edge.store.climate()["living"]["target_c"] != 28 and s.by_hand() == set()


def test_gas_stops_it_like_everything_else(edge, clock, db):  # noqa: F811
    climate(edge, clock, 29.0, 50.0)
    gas(edge, clock, 0.4, 0.4, 0.4)
    climate(edge, clock, 29.0, 50.0)
    with ApiStore(db) as s:
        s.set_auto(True)
    edge.climate.step(edge.store)
    assert edge.store.climate()["living"]["doing"] == "held"


def test_a_reading_our_network_doubts_does_not_steer(edge, clock, db):  # noqa: F811
    climate(edge, clock, 29.0, 50.0)
    with ApiStore(db) as s:
        s.set_auto(True)
    edge._channels["living.temp"].doubt = Doubt(22.0, 29.5, 0.8)
    edge.climate.step(edge.store)
    now = edge.store.climate()["living"]
    assert now["doing"] == "off" and now["reason"] == DOUBT


def test_a_new_tenant_starts_with_auto_off(edge, db):  # noqa: F811
    with ApiStore(db) as s:
        s.set_auto(True)
        s.start_tenancy()
        assert s.auto_since() is None and s.by_hand() is None
