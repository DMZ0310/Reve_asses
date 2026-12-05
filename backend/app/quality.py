"""Deterministic data-quality detection. The detectors decide *what is wrong*; the AI layer
only proposes *what to do about it*, and only for issues where a safe fix can exist."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

from .normalization import (
    CANONICAL_COUNTRIES,
    CANONICAL_MANUFACTURERS,
    CANONICAL_STATUSES,
    COUNTRY_ALIASES,
    MANUFACTURER_ALIASES,
    STATUS_ALIASES,
    is_missing_serial,
    lookup,
    parse_date,
    serial_key,
)

# issue_type -> (field the fix would change, may the AI propose a value?)
ISSUE_POLICY: dict[str, tuple[str, bool]] = {
    "country_variant": ("country", True),
    "status_variant": ("status", True),
    "manufacturer_variant": ("manufacturer", True),
    "date_format": ("purchase_date", True),      # field is overridden per issue (purchase/warranty)
    # Review-only: a correct value cannot be derived from the data, so the AI must never invent one.
    "missing_serial": ("serial_number", False),
    "duplicate_serial": ("serial_number", False),
    "duplicate_asset_tag": ("asset_tag", False),
    "warranty_before_purchase": ("warranty_end", False),
    "invalid_cost": ("cost", False),
}

ALLOWED_VALUES = {
    "country": CANONICAL_COUNTRIES,
    "status": CANONICAL_STATUSES,
    "manufacturer": CANONICAL_MANUFACTURERS,
}


@dataclass
class Issue:
    device_id: int
    asset_tag: str
    issue_type: str
    field: str
    current_value: str | None
    context: dict = field(default_factory=dict)

    @property
    def can_suggest_value(self) -> bool:
        return ISSUE_POLICY[self.issue_type][1]

    @property
    def key(self) -> tuple:
        return (self.device_id, self.issue_type, self.field, self.current_value or "")

    @property
    def cache_key(self) -> tuple | None:
        """Pure value-mapping issues depend only on the text, so one answer serves all rows."""
        if self.issue_type in {"country_variant", "status_variant", "manufacturer_variant", "date_format"}:
            return (self.issue_type, self.field, self.current_value)
        return None


def _rows(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM devices ORDER BY id")]


def detect_issues(conn: sqlite3.Connection, issue_types: set[str] | None = None) -> list[Issue]:
    rows = _rows(conn)
    want = lambda t: issue_types is None or t in issue_types  # noqa: E731
    out: list[Issue] = []

    serial_groups: dict[str, list[dict]] = defaultdict(list)
    tag_groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        tag_groups[r["asset_tag"].strip().upper()].append(r)
        if not is_missing_serial(r["serial_number"]):
            serial_groups[serial_key(r["serial_number"])].append(r)

    def peer_info(group: list[dict], me: dict) -> list[dict]:
        return [{"asset_tag": g["asset_tag"], "device_type": g["device_type"], "manufacturer": g["manufacturer"],
                 "model": g["model"], "country": g["country"]} for g in group if g["id"] != me["id"]]

    for r in rows:
        tag, did = r["asset_tag"], r["id"]

        if want("missing_serial") and is_missing_serial(r["serial_number"]):
            out.append(Issue(did, tag, "missing_serial", "serial_number", r["serial_number"],
                             {"device_type": r["device_type"], "manufacturer": r["manufacturer"], "model": r["model"]}))

        if want("duplicate_serial") and not is_missing_serial(r["serial_number"]):
            grp = serial_groups[serial_key(r["serial_number"])]
            if len(grp) > 1:
                out.append(Issue(did, tag, "duplicate_serial", "serial_number", r["serial_number"],
                                 {"also_used_by": peer_info(grp, r),
                                  "this_device": {"device_type": r["device_type"], "manufacturer": r["manufacturer"],
                                                  "model": r["model"], "country": r["country"]}}))

        if want("duplicate_asset_tag"):
            grp = tag_groups[tag.strip().upper()]
            if len(grp) > 1:
                out.append(Issue(did, tag, "duplicate_asset_tag", "asset_tag", tag,
                                 {"also_used_by": peer_info(grp, r),
                                  "this_device": {"serial_number": r["serial_number"], "model": r["model"]}}))

        if want("warranty_before_purchase"):
            p, w = parse_date(r["purchase_date"]), parse_date(r["warranty_end"])
            if p and w and w.iso < p.iso:
                out.append(Issue(did, tag, "warranty_before_purchase", "warranty_end", r["warranty_end"],
                                 {"purchase_date": r["purchase_date"], "warranty_end": r["warranty_end"],
                                  "days_before": (_days(p.iso) - _days(w.iso))}))

        for fld, issue_type, table, canon in (
            ("country", "country_variant", COUNTRY_ALIASES, CANONICAL_COUNTRIES),
            ("status", "status_variant", STATUS_ALIASES, CANONICAL_STATUSES),
            ("manufacturer", "manufacturer_variant", MANUFACTURER_ALIASES, CANONICAL_MANUFACTURERS),
        ):
            val = r[fld]
            if want(issue_type) and val and val.strip() and val not in canon:
                out.append(Issue(did, tag, issue_type, fld, val,
                                 {"known_alias": lookup(table, val) is not None}))

        if want("date_format"):
            for fld in ("purchase_date", "warranty_end"):
                val = r[fld]
                if val and val.strip():
                    p = parse_date(val)
                    if p is None or not p.was_iso:
                        out.append(Issue(did, tag, "date_format", fld, val,
                                         {"parsed_as_day_first": p.iso if p else None,
                                          "ambiguous_day_month": bool(p and p.ambiguous)}))

        if want("invalid_cost") and (r["cost"] is None or r["cost"] < 0):
            out.append(Issue(did, tag, "invalid_cost", "cost", None if r["cost"] is None else str(r["cost"]),
                             {"reason": "missing" if r["cost"] is None else "negative",
                              "device_type": r["device_type"], "model": r["model"]}))
    return out


def _days(iso: str) -> int:
    from datetime import date
    y, m, d = map(int, iso.split("-"))
    return date(y, m, d).toordinal()


def report(conn: sqlite3.Connection) -> dict:
    issues = detect_issues(conn)
    by_type: dict[str, int] = defaultdict(int)
    for i in issues:
        by_type[i.issue_type] += 1
    return {"total_issues": len(issues), "by_type": dict(sorted(by_type.items())),
            "devices_affected": len({i.device_id for i in issues})}
