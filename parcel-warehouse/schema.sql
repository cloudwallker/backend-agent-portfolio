CREATE TABLE IF NOT EXISTS import_batch (
    id INTEGER PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    created_at TEXT NOT NULL,
    accepted INTEGER NOT NULL DEFAULT 0,
    duplicates INTEGER NOT NULL DEFAULT 0,
    rejected INTEGER NOT NULL DEFAULT 0,
    late_events INTEGER NOT NULL DEFAULT 0,
    affected_days TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS import_confirmation (
    preview_id TEXT PRIMARY KEY,
    input_digest TEXT NOT NULL,
    batch_id INTEGER NOT NULL REFERENCES import_batch(id)
);
CREATE TABLE IF NOT EXISTS scan_event (
    event_id TEXT PRIMARY KEY,
    parcel_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('SHIPPED','ARRIVED','DELIVERED')),
    occurred_at TEXT NOT NULL,
    promised_at TEXT,
    local_day TEXT NOT NULL,
    station TEXT NOT NULL,
    batch_id INTEGER NOT NULL REFERENCES import_batch(id),
    row_number INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS scan_parcel_time ON scan_event(parcel_id,occurred_at,event_id);
CREATE INDEX IF NOT EXISTS scan_watermark ON scan_event(occurred_at);
CREATE TABLE IF NOT EXISTS quarantine (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES import_batch(id),
    row_number INTEGER NOT NULL,
    reason TEXT NOT NULL,
    raw TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS parcel_fact (
    parcel_id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    ship_id TEXT NOT NULL REFERENCES scan_event(event_id),
    delivery_id TEXT REFERENCES scan_event(event_id),
    shipped_at TEXT NOT NULL,
    promised_at TEXT NOT NULL,
    delivered_at TEXT
);
CREATE INDEX IF NOT EXISTS fact_day ON parcel_fact(day);
CREATE TABLE IF NOT EXISTS daily_metric (
    day TEXT PRIMARY KEY,
    shipped INTEGER NOT NULL,
    delivered INTEGER NOT NULL,
    on_time INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    last_batch_id INTEGER NOT NULL REFERENCES import_batch(id)
);
CREATE TABLE IF NOT EXISTS partition_change (
    batch_id INTEGER NOT NULL REFERENCES import_batch(id),
    day TEXT NOT NULL,
    revision INTEGER NOT NULL,
    shipped INTEGER NOT NULL,
    delivered INTEGER NOT NULL,
    on_time INTEGER NOT NULL,
    PRIMARY KEY(batch_id,day)
);
CREATE TABLE IF NOT EXISTS investigation (
    id TEXT PRIMARY KEY, day TEXT NOT NULL, created_at TEXT NOT NULL, snapshot TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS investigation_created ON investigation(created_at DESC);
CREATE INDEX IF NOT EXISTS pending_deadline ON parcel_fact(promised_at,parcel_id) WHERE delivered_at IS NULL;
CREATE TABLE IF NOT EXISTS followup_query (
    id TEXT PRIMARY KEY, generated_at TEXT NOT NULL, reference_at TEXT NOT NULL,
    mode TEXT NOT NULL, window_minutes INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS followup_generated ON followup_query(generated_at);
CREATE TABLE IF NOT EXISTS followup_item (
    query_id TEXT NOT NULL REFERENCES followup_query(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, parcel_id TEXT NOT NULL, day TEXT NOT NULL,
    promised_at TEXT NOT NULL, shipped_at TEXT NOT NULL, bucket TEXT NOT NULL,
    ship_id TEXT NOT NULL REFERENCES scan_event(event_id), last_id TEXT NOT NULL REFERENCES scan_event(event_id),
    PRIMARY KEY(query_id,position), UNIQUE(query_id,parcel_id)
);
CREATE TABLE IF NOT EXISTS handoff (
    id INTEGER PRIMARY KEY, parcel_id TEXT NOT NULL UNIQUE,
    investigation_id TEXT NOT NULL REFERENCES investigation(id),
    finding TEXT NOT NULL, team TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('open','closed')),
    version INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handoff_event (
    handoff_id INTEGER NOT NULL REFERENCES handoff(id), version INTEGER NOT NULL,
    action TEXT NOT NULL, team TEXT NOT NULL, note TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY(handoff_id,version)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS dispatch_manifest (
    id INTEGER PRIMARY KEY, station TEXT NOT NULL, day TEXT NOT NULL,
    version INTEGER NOT NULL, filename TEXT NOT NULL, digest TEXT NOT NULL, created_at TEXT NOT NULL,
    UNIQUE(station,day,version)
);
CREATE TABLE IF NOT EXISTS dispatch_line (
    manifest_id INTEGER NOT NULL REFERENCES dispatch_manifest(id),
    parcel_id TEXT NOT NULL, row_number INTEGER NOT NULL,
    PRIMARY KEY(manifest_id,parcel_id)
);
CREATE TABLE IF NOT EXISTS dispatch_check (
    id INTEGER PRIMARY KEY, manifest_id INTEGER NOT NULL REFERENCES dispatch_manifest(id),
    digest TEXT NOT NULL, created_at TEXT NOT NULL, counts TEXT NOT NULL, rows_json TEXT NOT NULL,
    UNIQUE(manifest_id,digest)
);
CREATE TABLE IF NOT EXISTS dispatch_case (
    id INTEGER PRIMARY KEY, station TEXT NOT NULL, day TEXT NOT NULL, parcel_id TEXT NOT NULL,
    origin_check INTEGER NOT NULL REFERENCES dispatch_check(id), issue TEXT NOT NULL,
    team TEXT NOT NULL, original_row TEXT NOT NULL, created_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open','closed'))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_dispatch_case ON dispatch_case(station,day,parcel_id) WHERE state='open';
CREATE INDEX IF NOT EXISTS dispatch_queue ON dispatch_case(station,day,state,id);
CREATE INDEX IF NOT EXISTS dispatch_shift_open ON dispatch_case(station,team,day,id) WHERE state='open';
CREATE TABLE IF NOT EXISTS dispatch_case_batch (
    check_id INTEGER PRIMARY KEY REFERENCES dispatch_check(id), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dispatch_case_source (
    check_id INTEGER NOT NULL REFERENCES dispatch_case_batch(check_id),
    parcel_id TEXT NOT NULL, case_id INTEGER NOT NULL REFERENCES dispatch_case(id),
    PRIMARY KEY(check_id,parcel_id)
);
CREATE TABLE IF NOT EXISTS dispatch_resolution (
    case_id INTEGER PRIMARY KEY REFERENCES dispatch_case(id),
    check_id INTEGER NOT NULL REFERENCES dispatch_check(id),
    outcome TEXT NOT NULL CHECK(outcome IN ('matched_local','removed_from_plan','reassigned_first_shipment')),
    review_row TEXT, reviewer TEXT NOT NULL, note TEXT NOT NULL, reviewed_at TEXT NOT NULL
);

