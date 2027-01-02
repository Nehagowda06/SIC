"""All SQL lives here.

`EdgeStore` and `ApiStore` hold the write methods of their own process only, so
the single-writer rule is visible in the code. Both can read everything.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from importlib.resources import files
from pathlib import Path

from copilot.contracts import (
    Alert, EvidencePack, Flag, FlagDetail, GateResult, INVALIDATING, Inventory,
    Observation, Origin, Profile, RemoteReading,
)

from .clock import utc_now

BY_HAND = timedelta(hours=2)          # what a person sets counts more than Auto for this long

DEFAULT_DB = "data/copilot.db"


def db_path(explicit: str | None = None) -> str:
    return explicit or os.environ.get("COPILOT_DB") or DEFAULT_DB


def home_db(home_id: str, folder: str | Path | None = None) -> str:
    """Each home has its own file, so one home's questions can never return another home's rows."""
    return str(Path(folder or os.environ.get("COPILOT_HOMES_DIR") or "data/homes") / f"{home_id}.db")


class Store:
    """Read side. One instance per thread."""

    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread is off because FastAPI may open and close a
        # connection on different pool threads. It is never shared concurrently.
        self.db = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA busy_timeout = 5000")
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA synchronous = NORMAL")

    def init_schema(self) -> None:
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(files("copilot.store").joinpath("schema.sql").read_text(encoding="utf-8"))
        # Added after the first version, so an older file gets it here.
        if "failed" not in {r["name"] for r in self.db.execute("PRAGMA table_info(responses)")}:
            self.db.execute("ALTER TABLE responses ADD COLUMN failed TEXT NOT NULL DEFAULT '[]'")

    def close(self) -> None:
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    # ------------------------------------------------------------------ reads

    def edge_status(self) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM edge_status WHERE id = 1").fetchone()

    def inventory(self, hash_: str) -> Inventory:
        row = self.db.execute("SELECT json FROM inventory_versions WHERE hash = ?", (hash_,)).fetchone()
        return Inventory.model_validate_json(row["json"])

    def _observations(self, rows) -> list[Observation]:
        rows = list(rows)
        flags: dict[int, list[Flag]] = {}
        ids = [r["id"] for r in rows]
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" * len(chunk))
            for f in self.db.execute(
                f"SELECT observation_id, flag FROM quality_flags WHERE observation_id IN ({marks})", chunk
            ):
                flags.setdefault(f["observation_id"], []).append(Flag(f["flag"]))
        return [
            Observation(
                **{k: r[k] for k in r.keys() if k != "inventory_hash"},
                flags=flags.get(r["id"], []),
            )
            for r in rows
        ]

    def recent(self, channel_id: str, boot_id: str, limit: int = 30) -> list[Observation]:
        """Newest first."""
        return self._observations(self.db.execute(
            "SELECT * FROM observations WHERE channel_id = ? AND boot_id = ?"
            " ORDER BY mono_ns DESC, id DESC LIMIT ?", (channel_id, boot_id, limit)))

    def window(self, channel_id: str, boot_id: str, since_ns: int, origin: Origin, until_ns: int | None = None) -> list[Observation]:
        """Oldest first, `until_ns` itself left out. Never mixes origins, so simulated rows cannot reach a live trend."""
        return self._observations(self.db.execute(
            "SELECT * FROM observations WHERE channel_id = ? AND boot_id = ? AND mono_ns >= ?"
            " AND origin = ? AND mono_ns < ? ORDER BY mono_ns, id", (channel_id, boot_id, since_ns, origin.value, 2**63 - 1 if until_ns is None else until_ns)))

    def reading_at(self, channel_id: str, boot_id: str, at_ns: int) -> Observation | None:
        """The last reading that was not a failure, up to a moment."""
        return next(iter(self._observations(self.db.execute(
            "SELECT * FROM observations WHERE channel_id = ? AND boot_id = ? AND mono_ns <= ? AND value IS NOT NULL"
            " ORDER BY mono_ns DESC, id DESC LIMIT 1", (channel_id, boot_id, at_ns)))), None)

    def meter_hours(self, channel_id: str, since_utc: str) -> dict[str, float]:
        return dict(self.db.execute("SELECT hour_utc, kwh FROM meter_hours WHERE channel_id = ? AND hour_utc >= ?", (channel_id, since_utc)).fetchall())

    def equipment_starts(self, control_id: str) -> list[dict]:
        """Oldest first."""
        return [dict(r) for r in self.db.execute("SELECT * FROM equipment_starts WHERE control_id = ? ORDER BY day, run", (control_id,))]

    def by_id_range(self, channel_id: str, first: int, last: int, limit: int = 200) -> list[Observation]:
        """Rows behind a piece of evidence, newest first."""
        return self._observations(self.db.execute(
            "SELECT * FROM observations WHERE channel_id = ? AND id BETWEEN ? AND ?"
            " ORDER BY id DESC LIMIT ?", (channel_id, first, last, limit)))

    def count_id_range(self, channel_id: str, first: int, last: int) -> int:
        return self.db.execute(
            "SELECT COUNT(*) FROM observations WHERE channel_id = ? AND id BETWEEN ? AND ?",
            (channel_id, first, last)).fetchone()[0]

    def flag_details(self, observation_id: int) -> dict[str, str]:
        return {r["flag"]: r["detail"] for r in self.db.execute(
            "SELECT flag, detail FROM quality_flags WHERE observation_id = ?", (observation_id,))}

    def alerts(self, limit: int = 50) -> list[Alert]:
        rows = self.db.execute(
            f"SELECT * FROM ({self._ALERTS}) ORDER BY id DESC LIMIT ?", (None, None, limit))
        return [self._alert(r) for r in rows]

    # When it was confirmed: by one role, or by anyone when no role is given.
    _ALERTS = ("SELECT a.*, (SELECT MIN(ts_utc) FROM alert_acks k WHERE k.alert_id = a.id"
               " AND (? IS NULL OR k.acked_by = ?)) AS acked_utc FROM alerts a")

    def open_alerts(self, seen_by: str | None = None) -> list[Alert]:
        """Everything still needing attention from this role, however old it is."""
        rows = self.db.execute(
            f"SELECT * FROM ({self._ALERTS}) WHERE state = 'active' OR (state = 'cleared' AND acked_utc IS NULL)"
            " ORDER BY id DESC", (seen_by, seen_by))
        return [self._alert(r) for r in rows]

    def acks(self) -> dict[int, dict[str, str]]:
        found: dict[int, dict[str, str]] = {}
        for r in self.db.execute("SELECT * FROM alert_acks"):
            found.setdefault(r["alert_id"], {})[r["acked_by"]] = r["ts_utc"]
        return found

    def averages(self, channel_id: str, boot_id: str, now_ns: int, window_s: int, step_s: int,
                 origin: Origin) -> dict[int, float]:
        """Mean of the usable readings in each step, counted back from now."""
        bad = ",".join(f"'{f.value}'" for f in INVALIDATING)
        return {r[0]: r[1] for r in self.db.execute(
            "SELECT (? - mono_ns) / ? AS step, AVG(value) FROM observations o"
            " WHERE channel_id = ? AND boot_id = ? AND mono_ns >= ? AND origin = ? AND value IS NOT NULL"
            f" AND NOT EXISTS (SELECT 1 FROM quality_flags f WHERE f.observation_id = o.id AND f.flag IN ({bad}))"
            " GROUP BY step", (now_ns, step_s * 10**9, channel_id, boot_id, now_ns - window_s * 10**9, origin.value))}

    def usable_counts(self, channel_id: str, boot_id: str, since_ns: int) -> tuple[int, int, int | None]:
        """(usable rows, all rows, monotonic time of the first row) since a moment."""
        bad = ",".join(f"'{f.value}'" for f in INVALIDATING)
        r = self.db.execute(
            "SELECT COUNT(CASE WHEN value IS NOT NULL AND NOT EXISTS (SELECT 1 FROM quality_flags f"
            f" WHERE f.observation_id = o.id AND f.flag IN ({bad})) THEN 1 END), COUNT(*), MIN(mono_ns)"
            " FROM observations o WHERE channel_id = ? AND boot_id = ? AND mono_ns >= ?",
            (channel_id, boot_id, since_ns)).fetchone()
        return r[0], r[1], r[2]

    @staticmethod
    def _alert(r: sqlite3.Row) -> Alert:
        d = {k: r[k] for k in r.keys() if k != "session_id"}
        d["observation_ids"] = json.loads(d["observation_ids"])
        return Alert(**d)

    def events(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))]

    def events_after(self, event_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM events WHERE id > ? ORDER BY id", (event_id,))]

    def last_event_id(self) -> int:
        return self.db.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]

    def profile(self, default: Profile) -> Profile:
        row = self.db.execute("SELECT json FROM profile WHERE id = 1").fetchone()
        return Profile.model_validate_json(row["json"]) if row else default

    def calibration(self, channel_id: str) -> dict[str, float] | None:
        row = self.db.execute(
            "SELECT values_json FROM calibrations WHERE channel_id = ? AND kind = 'calibration'"
            " ORDER BY id DESC LIMIT 1", (channel_id,)).fetchone()
        return json.loads(row["values_json"]) if row else None

    def burn_in_done(self, channel_id: str) -> bool:
        return self.db.execute(
            "SELECT 1 FROM calibrations WHERE channel_id = ? AND kind = 'burn_in'", (channel_id,)
        ).fetchone() is not None

    # ---------------------------------------------------- temperature control

    def auto_since(self) -> str | None:
        """When the tenant switched Auto on, or None while it is off."""
        row = self.db.execute("SELECT on_, ts_utc FROM auto_mode ORDER BY id DESC LIMIT 1").fetchone()
        return row["ts_utc"] if row and row["on_"] else None

    def by_hand(self) -> set[str] | None:
        """Rooms and switches that a person has set since Auto began, less than two hours ago. None while Auto is off."""
        since = self.auto_since()
        if since is None:
            return None
        since = max(since, (datetime.fromisoformat(utc_now()) - BY_HAND).isoformat(timespec="milliseconds"))
        return {r[0] for r in self.db.execute(
            "SELECT zone_id FROM setpoints WHERE ts_utc > ? UNION SELECT switch_id FROM switch_wishes WHERE ts_utc > ?",
            (since, since))}

    def targets(self) -> dict[str, float | None]:
        """The temperature each room is set to now: by a person, or by Auto."""
        found, hands = self.setpoints(), self.by_hand()
        if hands is not None:
            found |= {z: row["target_c"] for z, row in self.climate().items() if z not in hands}
        return found

    def doubt(self, channel_id: str, boot_id: str) -> dict | None:
        """The newest judgement of our own network about this sensor."""
        row = self.db.execute("SELECT * FROM doubts WHERE channel_id = ? ORDER BY id DESC LIMIT 1", (channel_id,)).fetchone()
        return dict(row) if row and row["boot_id"] == boot_id else None

    def setpoints(self) -> dict[str, float | None]:
        """Room -> what a person asked for. A room nobody has set is not in it."""
        return {r["zone_id"]: r["target_c"] for r in self.db.execute(
            "SELECT zone_id, target_c FROM setpoints WHERE id IN (SELECT MAX(id) FROM setpoints GROUP BY zone_id)")}

    def climate(self) -> dict[str, dict]:
        """Room -> the last thing its control did."""
        return {r["zone_id"]: dict(r) for r in self.db.execute(
            "SELECT * FROM climate_log WHERE id IN (SELECT MAX(id) FROM climate_log GROUP BY zone_id)")}

    def day_plans(self) -> dict[str, dict]:
        """Control -> its newest plan for the hours to come."""
        return {r["control_id"]: dict(r) | {"plan": json.loads(r["json"])} for r in self.db.execute("SELECT * FROM day_plans")}

    def climate_log(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM climate_log ORDER BY id DESC LIMIT ?", (limit,))]

    def equipment_log(self, table: str, id_: str, since_utc: str) -> list[dict]:
        """What a room's control (`climate_log`) or a switch (`switch_log`) did since a moment, oldest first, and the last thing before it."""
        column = {"climate_log": "zone_id", "switch_log": "switch_id"}[table]
        return [dict(r) for r in self.db.execute(
            f"SELECT * FROM {table} WHERE {column} = ? AND id >= COALESCE((SELECT MAX(id) FROM {table} WHERE {column} = ? AND ts_utc < ?), 0)"
            " ORDER BY id", (id_, id_, since_utc))]

    def flag_counts(self, channel_id: str, boot_id: str, since_ns: int) -> dict[str, int]:
        """Which checks this channel's readings failed since a moment, and how often. Only failures that make a reading unusable."""
        bad = ",".join(f"'{f.value}'" for f in INVALIDATING)
        return dict(self.db.execute(
            "SELECT f.flag, COUNT(*) FROM observations o JOIN quality_flags f ON f.observation_id = o.id"
            f" WHERE o.channel_id = ? AND o.boot_id = ? AND o.mono_ns >= ? AND f.flag IN ({bad}) GROUP BY f.flag ORDER BY 2 DESC",
            (channel_id, boot_id, since_ns)).fetchall())

    def newest_observation(self) -> int:
        """Rows are never deleted, so this is also how many there are."""
        return self.db.execute("SELECT COALESCE(MAX(id), 0) FROM observations").fetchone()[0]

    def switch_wishes(self) -> dict[str, bool]:
        """Switch -> on or off, as a person asked. One nobody has touched is not in it."""
        return {r["switch_id"]: bool(r["on_"]) for r in self.db.execute(
            "SELECT switch_id, on_ FROM switch_wishes WHERE id IN (SELECT MAX(id) FROM switch_wishes GROUP BY switch_id)")}

    def switches(self) -> dict[str, dict]:
        """Switch -> the last thing it did."""
        return {r["switch_id"]: dict(r) for r in self.db.execute(
            "SELECT * FROM switch_log WHERE id IN (SELECT MAX(id) FROM switch_log GROUP BY switch_id)")}

    def permissions(self, ask_id: int) -> dict[str, str]:
        """What the tenant said yes to in one answer."""
        return {r["key"]: r["text"] for r in self.db.execute(
            "SELECT key, text FROM permissions WHERE ask_id = ? ORDER BY id", (ask_id,))}

    # -------------------------------------------------- tenants and the manager

    def open_smell_report(self, since_utc: str) -> int | None:
        """A person's report of a gas smell that nobody has closed yet, if it is recent."""
        row = self.db.execute("SELECT MAX(id) FROM messages WHERE kind = 'smell' AND state <> 'done' AND ts_utc >= ?",
                              (since_utc,)).fetchone()
        return row[0]

    def recent_gas(self, since_utc: str) -> bool:
        """A gas alert ended, or a person reported a smell that nobody has closed, since then."""
        row = self.db.execute("SELECT 1 FROM alerts WHERE kind = 'GAS_RESPONSE_ELEVATED' AND (state = 'active' OR cleared_utc >= ?)", (since_utc,)).fetchone()
        return row is not None or self.open_smell_report(since_utc) is not None

    def messages(self, limit: int = 100, *, private: bool) -> list[dict]:
        """Newest first. `private` adds the notes staff wrote for themselves."""
        found = [dict(r) for r in self.db.execute("SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,))]
        replies: dict[int, list[dict]] = {}
        for r in self.db.execute("SELECT * FROM message_replies WHERE private <= ? ORDER BY id", (int(private),)):
            replies.setdefault(r["message_id"], []).append(
                {"author": r["author"], "private": bool(r["private"]), "text": r["text"], "ts_utc": r["ts_utc"]})
        for m in found:
            m["urgent"], m["context"], m["replies"] = bool(m["urgent"]), json.loads(m["context"]), replies.get(m["id"], [])
        return found

    def message_counts(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self.db.execute("SELECT state, COUNT(*) FROM messages GROUP BY state")}

    def messages_changed(self) -> str | None:
        return self.db.execute("SELECT MAX(updated_utc) FROM messages").fetchone()[0]

    def messages_since(self, ts_utc: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM messages WHERE ts_utc >= ?", (ts_utc,)).fetchone()[0]

    def unread(self) -> int:
        """Replies and notices from the manager that the tenant has not opened."""
        return self.db.execute(
            "SELECT (SELECT COUNT(*) FROM notices WHERE read_utc IS NULL) + (SELECT COUNT(DISTINCT m.id) FROM messages m"
            " JOIN message_replies r ON r.message_id = m.id WHERE r.author = 'staff' AND r.private = 0"
            " AND (m.read_utc IS NULL OR r.ts_utc > m.read_utc))").fetchone()[0]

    def notices(self, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM notices ORDER BY id DESC LIMIT ?", (limit,))]

    def monitors(self) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT id, label, paired_utc, seen_utc FROM monitors WHERE removed_utc IS NULL ORDER BY id")]

    def monitor_by_hash(self, token_hash: str) -> dict | None:
        row = self.db.execute("SELECT * FROM monitors WHERE token_hash = ? AND removed_utc IS NULL",
                              (token_hash,)).fetchone()
        return dict(row) if row else None

    def service_log(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM service_log ORDER BY id DESC LIMIT ?", (limit,))]

    def ever_usable(self, channel_id: str, boot_id: str) -> bool:
        """Has this sensor given one usable reading since the device started?"""
        bad = ",".join(f"'{f.value}'" for f in INVALIDATING)
        return self.db.execute(
            "SELECT 1 FROM observations o WHERE channel_id = ? AND boot_id = ? AND value IS NOT NULL AND NOT EXISTS"
            f" (SELECT 1 FROM quality_flags f WHERE f.observation_id = o.id AND f.flag IN ({bad})) LIMIT 1",
            (channel_id, boot_id)).fetchone() is not None

    def work_orders(self, limit: int = 200) -> list[dict]:
        """Newest first, each with its log."""
        rows = [dict(r) for r in self.db.execute("SELECT * FROM work_orders ORDER BY id DESC LIMIT ?", (limit,))]
        for r in rows:
            r["found"] = json.loads(r["found"]) if r["found"] else None
            words = self.db.execute("SELECT words, provider, model FROM work_words WHERE order_id = ?", (r["id"],)).fetchone()
            r["words"] = json.loads(words["words"]) | {"provider": words["provider"], "model": words["model"]} if words else None
            r["log"] = [dict(x) for x in self.db.execute("SELECT by_, text, ts_utc FROM work_log WHERE order_id = ? ORDER BY id", (r["id"],))]
        return rows

    def work_order(self, order_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM work_orders WHERE id = ?", (order_id,)).fetchone()
        return dict(row) if row else None

    def tenancy_started(self) -> str | None:
        return self.db.execute("SELECT MAX(ts_utc) FROM tenancies").fetchone()[0]

    def injections_after(self, injection_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM dev_injections WHERE id > ? ORDER BY id", (injection_id,))]

    def injections_since(self, ts_utc: str) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM dev_injections WHERE ts_utc >= ? ORDER BY id", (ts_utc,))]

    def mode(self) -> str | None:
        row = self.db.execute("SELECT mode FROM home_mode WHERE id = 1").fetchone()
        return row["mode"] if row else None

    def remote_readings(self) -> dict[str, dict]:
        return {r["channel_id"]: dict(r) for r in self.db.execute("SELECT * FROM remote_readings")}

    def last_injection_id(self) -> int:
        return self.db.execute("SELECT COALESCE(MAX(id), 0) FROM dev_injections").fetchone()[0]

    def response(self, response_id: int) -> dict | None:
        row = self.db.execute(
            f"{self._RESPONSES} WHERE r.id = ?", (response_id,)).fetchone()
        return self._response(row) if row else None

    def latest_response(self, ask_id: int) -> dict | None:
        row = self.db.execute(
            f"{self._RESPONSES} WHERE r.ask_id = ? ORDER BY r.id DESC LIMIT 1", (ask_id,)).fetchone()
        return self._response(row) if row else None

    _RESPONSES = ("SELECT r.*, a.question, a.trigger, a.asked_from, a.ts_utc AS asked_utc FROM responses r"
                  " JOIN asks a ON a.id = r.ask_id")

    def recent_responses(self, limit: int = 40) -> list[dict]:
        return [self._response(r) for r in self.db.execute(
            f"{self._RESPONSES} WHERE r.id IN (SELECT MAX(id) FROM responses GROUP BY ask_id)"
            " ORDER BY r.id DESC LIMIT ?", (limit,))]

    def snapshot(self, snapshot_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
        return dict(row) if row else None

    def latest_ask_id(self, trigger: str) -> int | None:
        row = self.db.execute("SELECT MAX(id) FROM asks WHERE trigger = ?", (trigger,)).fetchone()
        return row[0]

    @staticmethod
    def _response(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["pack"] = EvidencePack.model_validate_json(d.pop("pack_json"))
        d["gate"] = GateResult.model_validate_json(d.pop("gate_json"))
        d["failed"] = json.loads(d["failed"])
        d["is_fallback"], d["first_pass_ok"] = bool(d["is_fallback"]), bool(d["first_pass_ok"])
        return d

    def export_rows(self, session_id: str):
        return self.db.execute(
            "SELECT channel_id, value, raw, error, mono_ns FROM observations WHERE session_id = ?"
            " ORDER BY mono_ns, id", (session_id,))


class EdgeStore(Store):
    """Write methods of the edge process."""

    def save_inventory(self, inv: Inventory) -> str:
        h = inv.fingerprint()
        self.db.execute("INSERT OR IGNORE INTO inventory_versions VALUES (?, ?, ?)",
                        (h, inv.model_dump_json(), utc_now()))
        return h

    def heartbeat(self, session_id, boot_id, mono_ns, ts_utc, synced, inventory_hash) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO edge_status VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, os.getpid(), boot_id, mono_ns, ts_utc, int(synced), inventory_hash))

    def add_observation(
        self, *, channel_id, zone_id, value, raw, unit, error, ts_utc, mono_ns, boot_id,
        clock_synced, origin: Origin, session_id, inventory_hash,
        flags: list[FlagDetail], validator_version: str,
    ) -> int:
        with self.transaction():
            cur = self.db.execute(
                "INSERT INTO observations (channel_id, zone_id, value, raw, unit, error, ts_utc, mono_ns,"
                " boot_id, clock_synced, origin, session_id, inventory_hash)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (channel_id, zone_id, value, raw, unit, error, ts_utc, mono_ns, boot_id,
                 int(clock_synced), origin.value, session_id, inventory_hash))
            self.db.executemany(
                "INSERT INTO quality_flags VALUES (?, ?, ?, ?)",
                [(cur.lastrowid, f.flag.value, f.detail, validator_version) for f in flags])
        return cur.lastrowid

    def open_alert(self, *, kind, channel_id, zone_id, text, reason, boot_id, session_id,
                   onset_mono_ns, raised_mono_ns, raised_utc, observation_ids) -> int:
        return self.db.execute(
            "INSERT INTO alerts (kind, state, channel_id, zone_id, text, reason, boot_id, session_id,"
            " onset_mono_ns, raised_mono_ns, raised_utc, observation_ids)"
            " VALUES (?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, channel_id, zone_id, text, reason, boot_id, session_id, onset_mono_ns,
             raised_mono_ns, raised_utc, json.dumps(observation_ids))).lastrowid

    def set_alert_state(self, alert_id: int, state: str, ts_utc: str | None) -> None:
        self.db.execute("UPDATE alerts SET state = ?, cleared_utc = ? WHERE id = ?", (state, ts_utc, alert_id))

    def close_previous_session(self, session_id: str, ts_utc: str) -> None:
        """After a restart nobody is watching the old alerts, so stop calling them active.

        A gas alert becomes `cleared` and still waits for a person. If the gas
        response is still high, the new session raises a new alert in seconds.
        """
        self.db.execute(
            "UPDATE alerts SET cleared_utc = ?, state = CASE kind WHEN 'GAS_RESPONSE_ELEVATED'"
            " THEN 'cleared' ELSE 'resolved' END WHERE state = 'active' AND session_id <> ?",
            (ts_utc, session_id))
        self.db.execute("UPDATE events SET ended_utc = ? WHERE ended_utc IS NULL AND session_id <> ?",
                        (ts_utc, session_id))

    def start_event(self, *, condition_id, zone_id, label, session_id, boot_id, mono_ns, ts_utc) -> int:
        return self.db.execute(
            "INSERT INTO events (condition_id, zone_id, label, session_id, boot_id, started_mono_ns, started_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (condition_id, zone_id, label, session_id, boot_id, mono_ns, ts_utc)).lastrowid

    def end_event(self, event_id: int, ts_utc: str) -> None:
        self.db.execute("UPDATE events SET ended_utc = ? WHERE id = ?", (ts_utc, event_id))

    def log_climate(self, *, control_id, zone_id, doing, target_c, temp_c, reason, session_id, ts_utc) -> None:
        self.db.execute(
            "INSERT INTO climate_log (control_id, zone_id, doing, target_c, temp_c, reason, session_id, ts_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (control_id, zone_id, doing, target_c, temp_c, reason, session_id, ts_utc))

    def keep_plan(self, *, control_id, zone_id, plan: dict, session_id, ts_utc) -> None:
        self.db.execute("INSERT OR REPLACE INTO day_plans (control_id, zone_id, json, session_id, ts_utc) VALUES (?, ?, ?, ?, ?)",
                        (control_id, zone_id, json.dumps(plan), session_id, ts_utc))

    def drop_plan(self, control_id: str) -> None:
        self.db.execute("DELETE FROM day_plans WHERE control_id = ?", (control_id,))

    def log_switch(self, *, switch_id, zone_id, doing, wanted, reason, session_id, ts_utc) -> None:
        self.db.execute("INSERT INTO switch_log (switch_id, zone_id, doing, wanted, reason, session_id, ts_utc)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (switch_id, zone_id, doing, int(wanted), reason, session_id, ts_utc))

    def add_doubt(self, *, channel_id, boot_id, mono_ns, value, low, high, wrong) -> None:
        self.db.execute("INSERT INTO doubts (channel_id, boot_id, mono_ns, value, low, high, wrong) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (channel_id, boot_id, mono_ns, value, low, high, wrong))

    def add_calibration(self, channel_id: str, kind: str, values: dict, method: str) -> None:
        self.db.execute(
            "INSERT INTO calibrations (channel_id, kind, values_json, method, ts_utc) VALUES (?, ?, ?, ?, ?)",
            (channel_id, kind, json.dumps(values), method, utc_now()))


class ApiStore(Store):
    """Write methods of the api process."""

    def save_profile(self, profile: Profile) -> None:
        self.db.execute("INSERT OR REPLACE INTO profile VALUES (1, ?, ?)",
                        (profile.model_dump_json(), utc_now()))

    def acknowledge(self, alert_id: int, acked_by: str) -> bool:
        if not self.db.execute("SELECT 1 FROM alerts WHERE id = ?", (alert_id,)).fetchone():
            return False
        self.db.execute("INSERT OR IGNORE INTO alert_acks VALUES (?, ?, ?)", (alert_id, acked_by, utc_now()))
        return True

    def add_ask(self, trigger: str, question: str, asked_from: str, event_id: int | None = None) -> int:
        return self.db.execute(
            "INSERT INTO asks (trigger, asked_from, question, event_id, ts_utc) VALUES (?, ?, ?, ?, ?)",
            (trigger, asked_from, question, event_id, utc_now())).lastrowid

    def add_snapshot(self, path: str, source: str, sha256: str) -> int:
        return self.db.execute("INSERT INTO snapshots (path, source, sha256, ts_utc) VALUES (?, ?, ?, ?)",
                               (path, source, sha256, utc_now())).lastrowid

    def add_setpoint(self, zone_id: str, target_c: float | None) -> None:
        self.db.execute("INSERT INTO setpoints (zone_id, target_c, ts_utc) VALUES (?, ?, ?)",
                        (zone_id, target_c, utc_now()))

    def set_auto(self, on: bool) -> None:
        self.db.execute("INSERT INTO auto_mode (on_, ts_utc) VALUES (?, ?)", (int(on), utc_now()))

    def add_switch_wish(self, switch_id: str, on: bool) -> None:
        self.db.execute("INSERT INTO switch_wishes (switch_id, on_, ts_utc) VALUES (?, ?, ?)",
                        (switch_id, int(on), utc_now()))

    def add_permission(self, ask_id: int, key: str, text: str) -> None:
        self.db.execute("INSERT INTO permissions (ask_id, key, text, ts_utc) VALUES (?, ?, ?, ?)",
                        (ask_id, key, text, utc_now()))

    def add_message(self, *, kind: str, zone_id: str | None, text: str, urgent: bool, context: list[dict]) -> int:
        now = utc_now()
        return self.db.execute(
            "INSERT INTO messages (kind, zone_id, text, urgent, state, context, ts_utc, updated_utc)"
            " VALUES (?, ?, ?, ?, 'new', ?, ?, ?)",
            (kind, zone_id, text, int(urgent), json.dumps(context, ensure_ascii=False), now, now)).lastrowid

    def set_message_state(self, message_id: int, state: str) -> bool:
        return self.db.execute("UPDATE messages SET state = ?, updated_utc = ? WHERE id = ?",
                               (state, utc_now(), message_id)).rowcount > 0

    def add_reply(self, message_id: int, author: str, text: str, private: bool = False) -> bool:
        if not self.db.execute("SELECT 1 FROM messages WHERE id = ?", (message_id,)).fetchone():
            return False
        now = utc_now()
        with self.transaction():
            self.db.execute("INSERT INTO message_replies (message_id, author, private, text, ts_utc)"
                            " VALUES (?, ?, ?, ?, ?)", (message_id, author, int(private), text, now))
            # A tenant who writes again on something seen or closed is waiting again.
            self.db.execute("UPDATE messages SET updated_utc = ?, state = CASE WHEN ? = 'resident'"
                            " AND state IN ('seen', 'done') THEN 'new' ELSE state END WHERE id = ?",
                            (now, author, message_id))
        return True

    def add_notice(self, text: str) -> None:
        self.db.execute("INSERT INTO notices (text, ts_utc) VALUES (?, ?)", (text, utc_now()))

    def mark_read(self) -> None:
        now = utc_now()
        with self.transaction():
            self.db.execute("UPDATE notices SET read_utc = ? WHERE read_utc IS NULL", (now,))
            self.db.execute("UPDATE messages SET read_utc = ?", (now,))

    def add_monitor(self, label: str, token_hash: str) -> None:
        self.db.execute("INSERT INTO monitors (label, token_hash, paired_utc) VALUES (?, ?, ?)",
                        (label, token_hash, utc_now()))

    def monitor_seen(self, monitor_id: int) -> None:
        self.db.execute("UPDATE monitors SET seen_utc = ? WHERE id = ?", (utc_now(), monitor_id))

    def remove_monitor(self, monitor_id: int) -> bool:
        return self.db.execute("UPDATE monitors SET removed_utc = ? WHERE id = ? AND removed_utc IS NULL",
                               (utc_now(), monitor_id)).rowcount > 0

    def add_service(self, text: str, channel_id: str | None) -> None:
        self.db.execute("INSERT INTO service_log (channel_id, text, ts_utc) VALUES (?, ?, ?)",
                        (channel_id, text, utc_now()))

    def add_work_order(self, *, place: str, kind: str, level: int, title: str, where: str, channel_id: str | None,
                       equipment_id: str | None, found: str | None, task: str, due_utc: str, text: str) -> int:
        now = utc_now()
        with self.transaction():
            order_id = self.db.execute(
                "INSERT INTO work_orders (place, kind, level, title, where_, channel_id, equipment_id, found, task, state, created_utc,"
                " due_utc, updated_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?, ?, ?)",
                (place, kind, level, title, where, channel_id, equipment_id, found, task, now, due_utc, now)).lastrowid
            self.db.execute("INSERT INTO work_log (order_id, by_, text, ts_utc) VALUES (?, 'app', ?, ?)", (order_id, text, now))
        return order_id

    def unworded_order(self) -> dict | None:
        """The newest order that waits for a person and that no model has put into sentences yet."""
        row = self.db.execute("SELECT id, kind, found FROM work_orders WHERE state = 'proposed' AND found IS NOT NULL"
                              " AND id NOT IN (SELECT order_id FROM work_words) ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def add_work_words(self, order_id: int, **row) -> None:
        columns = {"order_id": order_id, **row, "created_utc": utc_now()}
        with self.transaction():
            self.db.execute(f"INSERT OR IGNORE INTO work_words ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", tuple(columns.values()))

    def work_words(self, limit: int = 100) -> list[dict]:
        return [dict(r) | {"words": json.loads(r["words"])} for r in self.db.execute("SELECT * FROM work_words ORDER BY order_id DESC LIMIT ?", (limit,))]

    def change_work_order(self, order_id: int, was: tuple[str, ...], by: str, text: str, **new) -> bool:
        """False when it is not in one of the states `was` any more, so two people cannot decide twice."""
        now, columns = utc_now(), ", ".join(f"{k} = ?" for k in new)
        with self.transaction():
            changed = self.db.execute(
                f"UPDATE work_orders SET {columns}, updated_utc = ? WHERE id = ? AND state IN ({','.join('?' * len(was))})",
                (*new.values(), now, order_id, *was)).rowcount > 0
            if changed:
                self.db.execute("INSERT INTO work_log (order_id, by_, text, ts_utc) VALUES (?, ?, ?, ?)", (order_id, by, text, now))
        return changed

    def add_meter_hours(self, rows: list[tuple]) -> None:
        with self.transaction():
            self.db.executemany("INSERT OR IGNORE INTO meter_hours (channel_id, hour_utc, kwh, origin) VALUES (?, ?, ?, ?)", rows)

    def add_equipment_starts(self, rows: list[tuple]) -> None:
        with self.transaction():
            self.db.executemany("INSERT OR IGNORE INTO equipment_starts (control_id, run, doing, day, start_c, moved_c, origin)"
                                " VALUES (?, ?, ?, ?, ?, ?, ?)", rows)

    def start_tenancy(self) -> list[str]:
        """Remove everything personal the last tenant left. Returns the photo files to delete.

        Sensor readings and alerts stay: they are append-only and describe the building.
        The monitor shows a new tenant nothing from before this moment.
        """
        photos = [r[0] for r in self.db.execute("SELECT path FROM snapshots")]
        now = utc_now()
        with self.transaction():
            for table in ("permissions", "responses", "asks", "snapshots", "message_replies", "messages", "notices", "profile",
                          "setpoints", "switch_wishes", "auto_mode", "meter_hours"):
                self.db.execute(f"DELETE FROM {table}")
            self.db.execute("UPDATE monitors SET removed_utc = ? WHERE removed_utc IS NULL", (now,))
            self.db.execute("INSERT INTO tenancies (ts_utc) VALUES (?)", (now,))
        return photos

    def add_derived(self, rows: list[dict]) -> None:
        with self.transaction():
            self.db.executemany(
                "INSERT INTO derived (metric, function_version, channel_ids, window_s, n_used, n_excluded,"
                " obs_first, obs_last, value, ts_utc) VALUES (:metric, :function_version, :channel_ids,"
                " :window_s, :n_used, :n_excluded, :obs_first, :obs_last, :value, :ts_utc)", rows)

    def add_response(self, *, ask_id, provider, model, is_fallback, fallback_note, pack: EvidencePack,
                     raw_output: str, gate: GateResult, latency_ms: float, attempts: int = 1,
                     first_pass_ok: bool = True, failed: list[str] = ()) -> int:
        return self.db.execute(
            "INSERT INTO responses (ask_id, provider, model, is_fallback, fallback_note, pack_json,"
            " raw_output, attempts, first_pass_ok, gate_json, latency_ms, ts_utc, failed)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ask_id, provider, model, int(is_fallback), fallback_note, pack.model_dump_json(),
             raw_output, attempts, int(first_pass_ok), gate.model_dump_json(), latency_ms, utc_now(),
             json.dumps(list(failed)))).lastrowid

    def add_injection(self, channel_id: str, kind: str, value: float | None, duration_s: float) -> int:
        return self.db.execute(
            "INSERT INTO dev_injections (channel_id, kind, value, duration_s, ts_utc) VALUES (?, ?, ?, ?, ?)",
            (channel_id, kind, value, duration_s, utc_now())).lastrowid

    def set_mode(self, mode: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO home_mode (id, mode, ts_utc) VALUES (1, ?, ?)", (mode, utc_now()))

    def save_remote(self, readings: list[RemoteReading], received_ns: int) -> None:
        with self.transaction():
            self.db.executemany("INSERT OR REPLACE INTO remote_readings VALUES (?, ?, ?, ?, ?, ?)",
                                [(r.channel_id, r.value, r.raw, r.error, r.age_s, received_ns) for r in readings])
