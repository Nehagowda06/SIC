"""All SQL lives here.

`EdgeStore` and `ApiStore` hold the write methods of their own process only, so
the single-writer rule is visible in the code. Both can read everything.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

from copilot.contracts import (
    Alert, EvidencePack, Flag, FlagDetail, GateResult, INVALIDATING, Inventory,
    Observation, Origin, Profile,
)

from .clock import utc_now

DEFAULT_DB = "data/copilot.db"


def db_path(explicit: str | None = None) -> str:
    return explicit or os.environ.get("COPILOT_DB") or DEFAULT_DB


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

    def window(self, channel_id: str, boot_id: str, since_ns: int, origin: Origin) -> list[Observation]:
        """Oldest first. Never mixes origins, so simulated rows cannot reach a live trend."""
        return self._observations(self.db.execute(
            "SELECT * FROM observations WHERE channel_id = ? AND boot_id = ? AND mono_ns >= ?"
            " AND origin = ? ORDER BY mono_ns, id", (channel_id, boot_id, since_ns, origin.value)))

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

    def injections_after(self, injection_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM dev_injections WHERE id > ? ORDER BY id", (injection_id,))]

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

    def add_derived(self, rows: list[dict]) -> None:
        with self.transaction():
            self.db.executemany(
                "INSERT INTO derived (metric, function_version, channel_ids, window_s, n_used, n_excluded,"
                " obs_first, obs_last, value, ts_utc) VALUES (:metric, :function_version, :channel_ids,"
                " :window_s, :n_used, :n_excluded, :obs_first, :obs_last, :value, :ts_utc)", rows)

    def add_response(self, *, ask_id, provider, model, is_fallback, fallback_note, pack: EvidencePack,
                     raw_output: str, gate: GateResult, latency_ms: float, attempts: int = 1,
                     first_pass_ok: bool = True) -> int:
        return self.db.execute(
            "INSERT INTO responses (ask_id, provider, model, is_fallback, fallback_note, pack_json,"
            " raw_output, attempts, first_pass_ok, gate_json, latency_ms, ts_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ask_id, provider, model, int(is_fallback), fallback_note, pack.model_dump_json(),
             raw_output, attempts, int(first_pass_ok), gate.model_dump_json(), latency_ms, utc_now())).lastrowid

    def add_injection(self, channel_id: str, kind: str, value: float | None, duration_s: float) -> int:
        return self.db.execute(
            "INSERT INTO dev_injections (channel_id, kind, value, duration_s, ts_utc) VALUES (?, ?, ?, ?, ?)",
            (channel_id, kind, value, duration_s, utc_now())).lastrowid
