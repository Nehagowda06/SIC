-- Each table has exactly one writing process: see DESIGN.md section 6.

-- ---------------------------------------------------------------- edge writes
CREATE TABLE IF NOT EXISTS inventory_versions (
    hash        TEXT PRIMARY KEY,
    json        TEXT NOT NULL,
    first_used  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS edge_status (       -- one row, the heartbeat
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    session_id     TEXT NOT NULL,
    pid            INTEGER NOT NULL,
    boot_id        TEXT NOT NULL,
    mono_ns        INTEGER NOT NULL,
    ts_utc         TEXT NOT NULL,
    clock_synced   INTEGER NOT NULL,
    inventory_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS observations (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id     TEXT NOT NULL,
    zone_id        TEXT NOT NULL,
    value          REAL,                       -- NULL means the read failed
    raw            REAL,
    unit           TEXT NOT NULL,
    error          TEXT,
    ts_utc         TEXT NOT NULL,
    mono_ns        INTEGER NOT NULL,
    boot_id        TEXT NOT NULL,
    clock_synced   INTEGER NOT NULL,
    origin         TEXT NOT NULL CHECK (origin IN ('live', 'sim', 'replay')),
    session_id     TEXT NOT NULL,
    inventory_hash TEXT NOT NULL REFERENCES inventory_versions(hash),
    CHECK (value IS NOT NULL OR error IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS observations_by_channel
    ON observations (channel_id, boot_id, mono_ns);

CREATE TABLE IF NOT EXISTS quality_flags (
    observation_id    INTEGER NOT NULL REFERENCES observations(id),
    flag              TEXT NOT NULL,
    detail            TEXT NOT NULL,
    validator_version TEXT NOT NULL,
    PRIMARY KEY (observation_id, flag)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS calibrations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('calibration', 'burn_in')),
    values_json TEXT NOT NULL,                 -- e.g. {"r0": 9.8}
    method     TEXT NOT NULL,
    ts_utc     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL,
    state           TEXT NOT NULL CHECK (state IN ('active', 'cleared', 'resolved')),
    channel_id      TEXT NOT NULL,
    zone_id         TEXT NOT NULL,
    text            TEXT NOT NULL,
    reason          TEXT NOT NULL,
    boot_id         TEXT NOT NULL,
    session_id      TEXT NOT NULL,
    onset_mono_ns   INTEGER,
    raised_mono_ns  INTEGER NOT NULL,
    raised_utc      TEXT NOT NULL,
    cleared_utc     TEXT,
    observation_ids TEXT NOT NULL              -- JSON list
);

CREATE TABLE IF NOT EXISTS events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    condition_id   TEXT NOT NULL,
    zone_id        TEXT NOT NULL,
    label          TEXT NOT NULL,
    session_id     TEXT NOT NULL,
    boot_id        TEXT NOT NULL,
    started_mono_ns INTEGER NOT NULL,
    started_utc    TEXT NOT NULL,
    ended_utc      TEXT
);

-- Raw observations and their flags are append-only (DESIGN.md rule 7).
CREATE TRIGGER IF NOT EXISTS observations_no_update BEFORE UPDATE ON observations
    BEGIN SELECT RAISE(ABORT, 'observations are append-only'); END;
CREATE TRIGGER IF NOT EXISTS observations_no_delete BEFORE DELETE ON observations
    BEGIN SELECT RAISE(ABORT, 'observations are append-only'); END;
CREATE TRIGGER IF NOT EXISTS flags_no_update BEFORE UPDATE ON quality_flags
    BEGIN SELECT RAISE(ABORT, 'quality flags are append-only'); END;
CREATE TRIGGER IF NOT EXISTS flags_no_delete BEFORE DELETE ON quality_flags
    BEGIN SELECT RAISE(ABORT, 'quality flags are append-only'); END;

-- ----------------------------------------------------------------- api writes
CREATE TABLE IF NOT EXISTS profile (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    json    TEXT NOT NULL,
    ts_utc  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_acks (        -- residents and staff each confirm for themselves
    alert_id INTEGER NOT NULL REFERENCES alerts(id),
    acked_by TEXT NOT NULL CHECK (acked_by IN ('resident', 'staff')),
    ts_utc   TEXT NOT NULL,
    PRIMARY KEY (alert_id, acked_by)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS derived (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    metric           TEXT NOT NULL,
    function_version TEXT NOT NULL,
    channel_ids      TEXT NOT NULL,            -- JSON list
    window_s         INTEGER,
    n_used           INTEGER NOT NULL,
    n_excluded       INTEGER NOT NULL,
    obs_first        INTEGER NOT NULL,
    obs_last         INTEGER NOT NULL,
    value            REAL NOT NULL,
    ts_utc           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS asks (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger  TEXT NOT NULL CHECK (trigger IN ('user', 'event')),
    asked_from TEXT NOT NULL CHECK (asked_from IN ('monitor', 'dashboard', 'event')),
    question TEXT NOT NULL,
    event_id INTEGER REFERENCES events(id),
    ts_utc   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS responses (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ask_id        INTEGER NOT NULL REFERENCES asks(id),
    provider      TEXT NOT NULL,
    model         TEXT NOT NULL,
    is_fallback   INTEGER NOT NULL,            -- 1 when the template stood in for a model
    fallback_note TEXT,
    pack_json     TEXT NOT NULL,
    raw_output    TEXT NOT NULL,               -- the output that was used
    attempts      INTEGER NOT NULL,            -- 2 when the first output did not match the schema
    first_pass_ok INTEGER NOT NULL,
    gate_json     TEXT NOT NULL,
    latency_ms    REAL NOT NULL,
    ts_utc        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshots (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    path   TEXT NOT NULL,
    source TEXT NOT NULL,                      -- e.g. upload
    sha256 TEXT NOT NULL,
    ts_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dev_injections (    -- simulated channels only
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id TEXT NOT NULL,
    kind       TEXT NOT NULL,
    value      REAL,
    duration_s REAL NOT NULL,
    ts_utc     TEXT NOT NULL
);
