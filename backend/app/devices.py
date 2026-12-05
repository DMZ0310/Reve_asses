"""Device queries, validation and updates. Every write goes through `apply_changes`
so manual edits and approved AI suggestions share exactly the same rules and audit trail."""
from __future__ import annotations

import math
import re
import sqlite3

from .db import utcnow
from .normalization import (
    CANONICAL_COUNTRIES,
    CANONICAL_MANUFACTURERS,
    CANONICAL_STATUSES,
    DEVICE_TYPES,
    derive_fields,
    is_iso_date,
    normalize_country,
    normalize_manufacturer,
    normalize_status,
    parse_date,
    serial_key,
)

EDITABLE = (
    "asset_tag", "serial_number", "device_type", "manufacturer", "model", "status",
    "assigned_to", "country", "purchase_date", "warranty_end", "cost",
)
OUT_COLUMNS = ("id", *EDITABLE, "country_norm", "status_norm", "manufacturer_norm")

SORT_EXPR = {
    "id": "id",
    "asset_tag": "asset_tag COLLATE NOCASE",
    "serial_number": "serial_number COLLATE NOCASE",
    "device_type": "device_type COLLATE NOCASE",
    "manufacturer": "COALESCE(manufacturer_norm, manufacturer) COLLATE NOCASE",
    "model": "model COLLATE NOCASE",
    "status": "COALESCE(status_norm, status) COLLATE NOCASE",
    "assigned_to": "assigned_to COLLATE NOCASE",
    "country": "COALESCE(country_norm, country) COLLATE NOCASE",
    "purchase_date": "COALESCE(purchase_iso, purchase_date)",
    "warranty_end": "COALESCE(warranty_iso, warranty_end)",
    "cost": "cost",
}


class ValidationFailed(Exception):
    def __init__(self, errors: dict[str, str]):
        self.errors = errors
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))


class Conflict(Exception):
    pass


class NotFound(Exception):
    pass


# ------------------------------------------------------------------ reads
def _row(r: sqlite3.Row) -> dict:
    return {c: r[c] for c in OUT_COLUMNS}


def get_device(conn: sqlite3.Connection, device_id: int) -> dict:
    r = conn.execute(f"SELECT {', '.join(OUT_COLUMNS)} FROM devices WHERE id = ?", (device_id,)).fetchone()
    if r is None:
        raise NotFound(f"Device {device_id} not found")
    return _row(r)


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def list_devices(
    conn: sqlite3.Connection, *, q: str | None, country: str | None, status: str | None,
    device_type: str | None, manufacturer: str | None, sort: str, order: str, page: int, page_size: int,
) -> dict:
    where, params = [], []
    if q and q.strip():
        pat = _like(q.strip())
        cols = ("asset_tag", "serial_number", "model", "manufacturer", "assigned_to",
                "country", "country_norm", "status", "status_norm", "device_type")
        where.append("(" + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in cols) + ")")
        params += [pat] * len(cols)
    for col, norm, val in (("country", "country_norm", country), ("status", "status_norm", status),
                           ("manufacturer", "manufacturer_norm", manufacturer)):
        if val:
            where.append(f"({norm} = ? COLLATE NOCASE OR ({norm} IS NULL AND {col} = ? COLLATE NOCASE))")
            params += [val, val]
    if device_type:
        where.append("device_type = ? COLLATE NOCASE")
        params.append(device_type)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM devices {clause}", params).fetchone()[0]
    expr = SORT_EXPR[sort]
    direction = "DESC" if order == "desc" else "ASC"
    rows = conn.execute(
        f"SELECT {', '.join(OUT_COLUMNS)} FROM devices {clause} "
        f"ORDER BY ({expr}) IS NULL, {expr} {direction}, id ASC LIMIT ? OFFSET ?",
        [*params, page_size, (page - 1) * page_size],
    ).fetchall()
    return {"items": [_row(r) for r in rows], "total": total, "page": page, "page_size": page_size,
            "pages": max(1, math.ceil(total / page_size))}


def filter_options(conn: sqlite3.Connection) -> dict:
    def distinct(expr: str) -> list[str]:
        return [r[0] for r in conn.execute(
            f"SELECT DISTINCT {expr} v FROM devices WHERE {expr} IS NOT NULL ORDER BY v COLLATE NOCASE")]
    return {
        "countries": distinct("COALESCE(country_norm, country)"),
        "statuses": distinct("COALESCE(status_norm, status)"),
        "manufacturers": distinct("COALESCE(manufacturer_norm, manufacturer)"),
        "device_types": distinct("LOWER(device_type)"),
    }


def summary(conn: sqlite3.Connection) -> dict:
    def counts(expr: str) -> dict[str, int]:
        rows = conn.execute(
            f"SELECT COALESCE({expr}, 'Unknown') k, COUNT(*) n FROM devices GROUP BY k ORDER BY n DESC, k")
        return {r["k"]: r["n"] for r in rows}
    return {
        "total_devices": conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0],
        "by_status": counts("status_norm"),
        "by_country": counts("country_norm"),
        "by_device_type": counts("LOWER(device_type)"),
        "note": "Counts use normalized status/country so spelling variants are grouped together; "
                "values that cannot be normalized appear under their raw spelling or 'Unknown'.",
    }


def history(conn: sqlite3.Connection, device_id: int) -> list[dict]:
    get_device(conn, device_id)
    rows = conn.execute("SELECT * FROM device_history WHERE device_id = ? ORDER BY id DESC", (device_id,))
    return [dict(r) for r in rows]


# ------------------------------------------------------------- validation
_ASSET_TAG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,31}$")
_SERIAL = re.compile(r"^[A-Za-z0-9\-]{4,32}$")


def _one(field: str, value) -> object:
    """Validate and normalize one field value. Raises ValueError with a readable message."""
    if field in {"assigned_to", "model"}:
        v = (value or "").strip() or None
        if v and len(v) > 100:
            raise ValueError("must be at most 100 characters")
        if field == "model" and v is None:
            raise ValueError("model cannot be empty")
        return v
    if field == "cost":
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError("must be a number")
        try:
            v = float(value)
        except ValueError:
            raise ValueError("must be a number") from None
        if not math.isfinite(v) or v < 0 or v > 1_000_000:
            raise ValueError("must be between 0 and 1,000,000")
        return round(v, 2)
    if value is None or not str(value).strip():
        if field in {"serial_number", "purchase_date", "warranty_end"}:
            return None
        raise ValueError("cannot be empty")
    v = str(value).strip()
    if field == "asset_tag":
        if not _ASSET_TAG.match(v):
            raise ValueError("1-32 chars: letters, digits, '.', '_' or '-'")
        return v
    if field == "serial_number":
        if not _SERIAL.match(v):
            raise ValueError("4-32 chars: letters, digits or '-'")
        return v.upper()
    if field == "device_type":
        if v.lower() not in DEVICE_TYPES:
            raise ValueError(f"must be one of {', '.join(DEVICE_TYPES)}")
        return v.lower()
    if field == "manufacturer":
        n = normalize_manufacturer(v)
        if not n:
            raise ValueError(f"unknown manufacturer; use one of {', '.join(CANONICAL_MANUFACTURERS)}")
        return n
    if field == "status":
        n = normalize_status(v)
        if not n:
            raise ValueError(f"unknown status; use one of {', '.join(CANONICAL_STATUSES)}")
        return n
    if field == "country":
        n = normalize_country(v)
        if not n:
            raise ValueError(f"unknown country; use one of {', '.join(CANONICAL_COUNTRIES)}")
        return n
    if field in {"purchase_date", "warranty_end"}:
        if not is_iso_date(v):
            raise ValueError("must be a valid date in YYYY-MM-DD format")
        return v
    raise ValueError("field is not editable")


def validate_changes(conn: sqlite3.Connection, device: dict, changes: dict) -> dict:
    """Return normalized changes or raise ValidationFailed / Conflict."""
    errors: dict[str, str] = {}
    clean: dict = {}
    for f, v in changes.items():
        if f not in EDITABLE:
            errors[f] = "field is not editable"
            continue
        try:
            clean[f] = _one(f, v)
        except ValueError as e:
            errors[f] = str(e)
    if errors:
        raise ValidationFailed(errors)

    merged = {**device, **clean}
    if {"purchase_date", "warranty_end"} & clean.keys():
        p, w = parse_date(merged.get("purchase_date")), parse_date(merged.get("warranty_end"))
        if p and w and w.iso < p.iso:
            raise ValidationFailed({"warranty_end": "warranty end date cannot be before the purchase date"})

    if "asset_tag" in clean and clean["asset_tag"].lower() != device["asset_tag"].lower():
        if conn.execute("SELECT 1 FROM devices WHERE LOWER(asset_tag) = ? AND id != ?",
                        (clean["asset_tag"].lower(), device["id"])).fetchone():
            raise Conflict(f"asset_tag {clean['asset_tag']} is already used by another device")
    if clean.get("serial_number") and serial_key(clean["serial_number"]) != serial_key(device["serial_number"] or ""):
        if conn.execute("SELECT 1 FROM devices WHERE UPPER(REPLACE(serial_number,' ','')) = ? AND id != ?",
                        (serial_key(clean["serial_number"]), device["id"])).fetchone():
            raise Conflict(f"serial_number {clean['serial_number']} is already used by another device")
    return clean


def apply_changes(
    conn: sqlite3.Connection, device_id: int, changes: dict, *, source: str,
    suggestion_id: int | None = None, commit: bool = True,
) -> dict:
    """Validate, write, and audit. Unchanged values are ignored. Returns the updated device."""
    device = get_device(conn, device_id)
    clean = validate_changes(conn, device, changes)
    clean = {k: v for k, v in clean.items() if v != device[k]}
    if clean:
        merged = {**device, **clean}
        sets = {**clean, **derive_fields(merged)}
        conn.execute(f"UPDATE devices SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                     [*sets.values(), device_id])
        now = utcnow()
        for f, new in clean.items():
            conn.execute(
                "INSERT INTO device_history (device_id, field, old_value, new_value, source, suggestion_id, changed_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (device_id, f, None if device[f] is None else str(device[f]),
                 None if new is None else str(new), source, suggestion_id, now))
    if commit:
        conn.commit()
    return get_device(conn, device_id)
