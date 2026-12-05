"""CSV ingestion. Values are stored as supplied (trimmed); nothing is 'fixed' on import."""
from __future__ import annotations

import csv
import logging
import sqlite3
import sys
from dataclasses import dataclass, field

from .config import Settings
from .db import connect, init_db
from .normalization import derive_fields

log = logging.getLogger("assetdesk.import")

EXPECTED_COLUMNS = [
    "asset_tag", "serial_number", "device_type", "manufacturer", "model", "status",
    "assigned_to", "country", "purchase_date", "warranty_end", "cost",
]


@dataclass
class ImportResult:
    inserted: int = 0
    skipped: int = 0
    problems: list[str] = field(default_factory=list)


def _clean(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    return v or None


def _cost(v: str | None) -> float | None:
    v = _clean(v)
    if v is None:
        return None
    try:
        return float(v)
    except ValueError:
        return None


def import_csv(conn: sqlite3.Connection, csv_path: str) -> ImportResult:
    result = ImportResult()
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in EXPECTED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"CSV is missing required columns: {', '.join(missing)}")
        for line_no, raw in enumerate(reader, start=2):
            rec = {c: _clean(raw.get(c)) for c in EXPECTED_COLUMNS}
            if not rec["asset_tag"]:
                result.skipped += 1
                result.problems.append(f"line {line_no}: no asset_tag, row skipped")
                continue
            rec["cost"] = _cost(raw.get("cost"))
            if _clean(raw.get("cost")) and rec["cost"] is None:
                result.problems.append(f"line {line_no}: unparseable cost {raw.get('cost')!r} stored as empty")
            rec.update(derive_fields(rec))
            cols = list(rec)
            conn.execute(
                f"INSERT INTO devices ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                [rec[c] for c in cols],
            )
            result.inserted += 1
    conn.commit()
    return result


def import_if_empty(conn: sqlite3.Connection, csv_path: str) -> ImportResult | None:
    if conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0]:
        return None
    result = import_csv(conn, csv_path)
    log.info("Imported %s devices (%s skipped)", result.inserted, result.skipped)
    for p in result.problems:
        log.warning(p)
    return result


if __name__ == "__main__":  # python -m app.importer [--reset]
    logging.basicConfig(level=logging.INFO)
    s = Settings()
    c = connect(s.database_path)
    init_db(c)
    if "--reset" in sys.argv:
        c.executescript("DELETE FROM device_history; DELETE FROM suggestions; DELETE FROM devices;")
        c.commit()
    r = import_if_empty(c, s.csv_path)
    print("already populated" if r is None else f"imported {r.inserted}, skipped {r.skipped}")
