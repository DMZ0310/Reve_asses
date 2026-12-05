"""SQLite access. One short-lived connection per request."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Record as imported / as approved. asset_tag and serial_number are NOT unique
    -- on purpose: the data has duplicates and we must be able to store and flag them.
    asset_tag TEXT NOT NULL,
    serial_number TEXT,
    device_type TEXT,
    manufacturer TEXT,
    model TEXT,
    status TEXT,
    assigned_to TEXT,
    country TEXT,
    purchase_date TEXT,
    warranty_end TEXT,
    cost REAL,
    -- Derived, read-only helpers for filtering / sorting messy values.
    country_norm TEXT,
    status_norm TEXT,
    manufacturer_norm TEXT,
    purchase_iso TEXT,
    warranty_iso TEXT
);
CREATE INDEX IF NOT EXISTS ix_devices_asset_tag ON devices(asset_tag);
CREATE INDEX IF NOT EXISTS ix_devices_serial ON devices(serial_number);
CREATE INDEX IF NOT EXISTS ix_devices_country ON devices(country_norm);
CREATE INDEX IF NOT EXISTS ix_devices_status ON devices(status_norm);

CREATE TABLE IF NOT EXISTS suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    asset_tag TEXT NOT NULL,
    issue_type TEXT NOT NULL,
    field TEXT NOT NULL,
    current_value TEXT,
    suggested_value TEXT,
    reason TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK (confidence IN ('high','medium','low')),
    status TEXT NOT NULL CHECK (status IN ('pending','needs_review','approved','rejected','superseded')),
    source TEXT NOT NULL,
    validation_note TEXT,
    context TEXT,
    applied_value TEXT,
    decision_note TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_suggestions_status ON suggestions(status);
CREATE INDEX IF NOT EXISTS ix_suggestions_device ON suggestions(device_id);

CREATE TABLE IF NOT EXISTS device_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    source TEXT NOT NULL,           -- 'manual' | 'ai_suggestion' | 'manual_override'
    suggestion_id INTEGER REFERENCES suggestions(id),
    changed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_history_device ON device_history(device_id);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str) -> sqlite3.Connection:
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()
