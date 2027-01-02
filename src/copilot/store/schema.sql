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

CREATE TABLE IF NOT EXISTS doubts (            -- how sure our own network is about a reading, about once a minute
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id TEXT NOT NULL,
    boot_id    TEXT NOT NULL,
    mono_ns    INTEGER NOT NULL,
    value      REAL NOT NULL,                  -- the reading it is about, unchanged
    low        REAL NOT NULL,
    high       REAL NOT NULL,
    wrong      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS doubts_newest ON doubts (channel_id, id);

CREATE TABLE IF NOT EXISTS climate_log (       -- every change of what a control is doing, newest last
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    control_id TEXT NOT NULL,
    zone_id    TEXT NOT NULL,
    doing      TEXT NOT NULL CHECK (doing IN ('cooling', 'heating', 'idle', 'off', 'held', 'failed')),
    target_c   REAL,
    temp_c     REAL,
    reason     TEXT,
    session_id TEXT NOT NULL,
    ts_utc     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS day_plans (         -- written by the edge process: the newest plan of a control that plans ahead. Gone when Auto is off
    control_id TEXT PRIMARY KEY,
    zone_id    TEXT NOT NULL,
    json       TEXT NOT NULL,
    session_id TEXT NOT NULL,
    ts_utc     TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS switch_log (        -- every change of what a switch is doing, newest last
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    switch_id  TEXT NOT NULL,
    zone_id    TEXT NOT NULL,
    doing      TEXT NOT NULL CHECK (doing IN ('on', 'off', 'held', 'failed')),
    wanted     INTEGER NOT NULL,
    reason     TEXT,
    session_id TEXT NOT NULL,
    ts_utc     TEXT NOT NULL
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
    ts_utc        TEXT NOT NULL,
    failed        TEXT NOT NULL DEFAULT '[]'   -- JSON: models asked before this one, and what went wrong
);

CREATE TABLE IF NOT EXISTS snapshots (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    path   TEXT NOT NULL,
    source TEXT NOT NULL,                      -- e.g. upload
    sha256 TEXT NOT NULL,
    ts_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auto_mode (         -- the tenant's standing yes; the newest row counts
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    on_    INTEGER NOT NULL,
    ts_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS setpoints (         -- what a person asked for; the newest row of a room counts
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    zone_id  TEXT NOT NULL,
    target_c REAL,                             -- NULL switches the control off
    ts_utc   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS switch_wishes (     -- on or off, as a person asked; the newest row of a switch counts
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    switch_id TEXT NOT NULL,
    on_       INTEGER NOT NULL,
    ts_utc    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS permissions (       -- a suggestion the tenant said yes to, or that Auto's standing yes covered
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ask_id INTEGER NOT NULL REFERENCES asks(id) ON DELETE CASCADE,
    key    TEXT NOT NULL,                      -- what exactly, such as climate:living:24
    text   TEXT NOT NULL,
    ts_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (          -- from a tenant to the building manager
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    zone_id     TEXT,
    text        TEXT NOT NULL,
    urgent      INTEGER NOT NULL,
    state       TEXT NOT NULL CHECK (state IN ('new', 'seen', 'working', 'done')),
    context     TEXT NOT NULL,                 -- JSON: what the rooms were like at that moment
    ts_utc      TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    read_utc    TEXT                           -- when the tenant last opened it
);

CREATE TABLE IF NOT EXISTS message_replies (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    author     TEXT NOT NULL CHECK (author IN ('resident', 'staff')),
    private    INTEGER NOT NULL DEFAULT 0,     -- a staff note the tenant never sees
    text       TEXT NOT NULL,
    ts_utc     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notices (           -- from the building manager to this home
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    text     TEXT NOT NULL,
    ts_utc   TEXT NOT NULL,
    read_utc TEXT
);

CREATE TABLE IF NOT EXISTS monitors (          -- screens allowed to show this home
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    label       TEXT NOT NULL,
    token_hash  TEXT NOT NULL UNIQUE,
    paired_utc  TEXT NOT NULL,
    seen_utc    TEXT,
    removed_utc TEXT
);

CREATE TABLE IF NOT EXISTS service_log (       -- what an engineer did here
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id TEXT,
    text       TEXT NOT NULL,
    ts_utc     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tenancies (         -- a new tenant sees nothing from before the newest row
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS home_mode (         -- what the manager chose: demo or live. In the home's first file only
    id     INTEGER PRIMARY KEY CHECK (id = 1),
    mode   TEXT NOT NULL,
    ts_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS remote_readings (   -- the newest reading a Raspberry Pi sent. The edge process stores it for good
    channel_id  TEXT PRIMARY KEY,
    value       REAL,
    raw         REAL,
    error       TEXT,
    age_s       REAL NOT NULL,                 -- how old it was when it was sent
    received_ns INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS dev_injections (    -- simulated channels only
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id TEXT NOT NULL,
    kind       TEXT NOT NULL,
    value      REAL,
    duration_s REAL NOT NULL,
    ts_utc     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meter_hours (       -- written by the api process: what a meter counted in each full hour
    channel_id TEXT NOT NULL,
    hour_utc   TEXT NOT NULL,                  -- when the hour began
    kwh        REAL NOT NULL,
    origin     TEXT NOT NULL,
    PRIMARY KEY (channel_id, hour_utc)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS equipment_starts (  -- written by the api process: how far a room moved in the first half hour of a run
    control_id TEXT NOT NULL,
    run        INTEGER NOT NULL,               -- the row of climate_log with which it began. Below 0: from a recording
    doing      TEXT NOT NULL,                  -- cooling or heating
    day        TEXT NOT NULL,                  -- only the date, so that the list does not say when people are at home
    start_c    REAL NOT NULL,
    moved_c    REAL NOT NULL,                  -- above 0: the right way
    origin     TEXT NOT NULL,
    PRIMARY KEY (control_id, run)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_orders (       -- written by the api process: what the app found out, and what people decided
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    place        TEXT NOT NULL,                -- fault kind and the sensor or equipment, so one fault has one open order
    kind         TEXT NOT NULL,
    level        INTEGER NOT NULL,
    title        TEXT NOT NULL,
    where_       TEXT NOT NULL,
    channel_id   TEXT,
    equipment_id TEXT,
    found        TEXT,                         -- the investigation (JSON), or NULL when the cause is known already
    task         TEXT NOT NULL,
    state        TEXT NOT NULL,                -- proposed, approved, declined, gone, done
    created_utc  TEXT NOT NULL,
    due_utc      TEXT NOT NULL,
    updated_utc  TEXT NOT NULL,
    cause_found  TEXT,                         -- what the person who did it says it was
    note         TEXT NOT NULL DEFAULT '',
    result       TEXT                          -- fixed or still_there. The app looks again by itself
);
CREATE INDEX IF NOT EXISTS work_orders_place ON work_orders (place, id);

CREATE TABLE IF NOT EXISTS work_words (        -- written by the api process: the findings of an order in sentences, after the checks
    order_id      INTEGER PRIMARY KEY REFERENCES work_orders (id),
    words         TEXT NOT NULL,               -- JSON: what is shown, and what the checks said about each sentence of the model
    provider      TEXT NOT NULL,
    model         TEXT,
    raw           TEXT NOT NULL,               -- exactly what the model wrote. Never shown on the page Work
    attempts      INTEGER NOT NULL,
    first_pass_ok INTEGER NOT NULL,
    latency_ms    REAL NOT NULL,
    created_utc   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_log (          -- append-only: every change of a work order, and who made it
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES work_orders (id),
    by_      TEXT NOT NULL,                    -- app or staff
    text     TEXT NOT NULL,
    ts_utc   TEXT NOT NULL
);
