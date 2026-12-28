"""The history kept in Postgres. Runs against a real one: set COPILOT_TEST_HISTORY_URL, or these tests are skipped."""

import os
from datetime import datetime, timedelta, timezone

import pytest

from test_api import make  # noqa: F401  (a fixture)

from copilot.api.archive import KEEP, Archive, Unavailable

NOW = datetime(2026, 12, 27, 12, 0, 30, tzinfo=timezone.utc)
URL = os.environ.get("COPILOT_TEST_HISTORY_URL")
needs_postgres = pytest.mark.skipif(not URL, reason="COPILOT_TEST_HISTORY_URL is not set")


class Side:
    def __init__(self, side, rooms, origin="sim"):
        self.side, self.rooms, self.origin = side, rooms, origin

    def recent_history(self, window_s, step_s):
        return {"origin": self.origin, "rooms": self.rooms} if self.rooms else None


@pytest.fixture
def archive():
    a = Archive(URL, now=lambda: a.time)
    a.time = NOW
    a._run(lambda cur: cur.execute("DELETE FROM room_history"))
    yield a
    a._close()


@needs_postgres
def test_minutes_are_kept_once_and_gaps_stay_gaps(archive):
    side = Side("flat-101", {"living": {"air_temperature": [20, None, 22]}})
    archive.save([side, Side("flat-102", None)])
    side.rooms = {"living": {"air_temperature": [99, 99, 99]}}
    archive.save([side])                                     # only the gap is filled
    assert archive.read("flat-101", "sim", 600, 60) == {("living", "air_temperature"): {0: 22, 1: 99, 2: 20}}
    assert archive.read("flat-102", "sim", 600, 60) == {}


@needs_postgres
def test_sides_and_origins_never_mix(archive):
    line = {"living": {"air_temperature": [21]}}
    archive.save([Side("flat-101", line), Side("flat-101.live", line, "live"), Side("flat-10", line)])
    assert archive.read("flat-101", "live", 600, 60) == {}
    assert archive.read("flat-101.live", "sim", 600, 60) == {}
    assert archive.read("flat-101.live", "live", 600, 60)


@needs_postgres
def test_a_new_tenant_leaves_nothing_of_the_last_one(archive):
    line = {"living": {"air_temperature": [21]}}
    archive.save([Side(s, line) for s in ("flat-101", "flat-101.kit", "flat-1015", "flat-102")])
    archive.forget("flat-101")
    left = {s for s in ("flat-101", "flat-101.kit", "flat-1015", "flat-102") if archive.read(s, "sim", 600, 60)}
    assert left == {"flat-1015", "flat-102"}


@needs_postgres
def test_a_week_is_kept_and_no_more(archive):
    archive.save([Side("flat-101", {"living": {"air_temperature": [21]}})])
    archive.time = NOW + KEEP - timedelta(minutes=5)
    archive.tidy()
    assert archive.read("flat-101", "sim", int(KEEP.total_seconds()), 10080)
    archive.time = NOW + KEEP + timedelta(minutes=5)
    archive.tidy()
    archive.time = NOW
    assert archive.read("flat-101", "sim", 600, 60) == {}


@needs_postgres
def test_a_dead_connection_is_replaced(archive):
    archive._db.close()
    assert archive.read("flat-101", "sim", 600, 60) == {}


def test_a_database_that_is_away_is_not_waited_for_twice(caplog):
    pytest.importorskip("psycopg")
    a = Archive("postgresql://someone:hidden-word@127.0.0.1:1/x")
    for _ in range(2):
        with pytest.raises(Unavailable):
            a.read("flat-101", "sim", 600, 60)
    assert len(caplog.records) == 1 and "hidden-word" not in caplog.text


class Kept:
    """An archive that answers from memory."""

    def __init__(self, values=None):
        self.values, self.forgotten = values, []

    def read(self, side, origin, window_s, step_s):
        if self.values is None:
            raise Unavailable
        return {("living", "air_temperature"): self.values, ("attic", "air_temperature"): {0: 1.0}}

    def forget(self, home_id):
        if self.values is None:
            raise Unavailable
        self.forgotten.append(home_id)


def line(make, history, archive, window_s):
    history.ramp("living.temp", 20, 26, span_s=1200)
    client = make()
    client.app.state.service.archive = archive
    h = client.get(f"/api/home/history?window_s={window_s}").json()
    assert "attic" not in h["rooms"] and len(h["rooms"]["living"]["air_temperature"]) == h["steps"] == 60
    return h, h["rooms"]["living"]["air_temperature"]


def test_the_last_hour_uses_our_own_readings_first(make, history):
    h, t = line(make, history, Kept({0: 99.0, 50: 18.04}), 3600)
    assert t[-1] == pytest.approx(26, abs=0.5) and t[9] == 18.0 and t[0] is None
    assert h["longest_s"] == 7 * 86400


def test_a_week_comes_from_the_archive(make, history):
    _, t = line(make, history, Kept({3: 19.0, 60: 99.0}), 7 * 86400)
    assert t[-4] == 19.0 and t.count(None) == 59


def test_without_the_database_the_last_hour_still_works(make, history):
    h, t = line(make, history, Kept(None), 3600)
    assert t[-1] == pytest.approx(26, abs=0.5)


def test_without_an_archive_only_an_hour_is_offered(make, history):
    h, _ = line(make, history, None, 3600)
    assert h["longest_s"] == 3600
