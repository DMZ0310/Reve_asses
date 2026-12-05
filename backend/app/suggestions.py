"""Scan -> suggest -> human decision workflow.

Invariants (all covered by tests):
  * scanning never modifies a device record;
  * a suggestion only changes a device after an explicit approve call;
  * approval re-validates the value and refuses if the record changed since the suggestion;
  * rejecting leaves the device exactly as it was;
  * every applied change is written to device_history.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from . import devices as dev
from .ai.providers import Provider, ProviderError
from .ai.validation import SuggestionRejected, Validated, validate_suggestion
from .db import utcnow
from .quality import Issue, detect_issues
from .schemas import ISSUE_TYPES

log = logging.getLogger("assetdesk.suggestions")
OPEN = ("pending", "needs_review")


@dataclass
class _Outcome:
    validated: Validated | None
    failure: str | None


def _ask(provider: Provider, issue: Issue) -> _Outcome:
    try:
        return _Outcome(validate_suggestion(issue, provider.suggest(issue)), None)
    except SuggestionRejected as e:
        return _Outcome(None, f"AI output rejected: {e}")
    except ProviderError as e:
        return _Outcome(None, f"AI unavailable: {e}")
    except Exception:  # never let one bad call abort a whole scan
        log.exception("unexpected provider failure")
        return _Outcome(None, "AI error: unexpected failure")


def _same(db_value, text: str | None) -> bool:
    return (None if db_value is None else str(db_value)) == text


def _out(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["context"] = json.loads(d["context"]) if d.get("context") else None
    return d


def scan(conn: sqlite3.Connection, provider: Provider, issue_types: list[str] | None = None, workers: int = 4) -> dict:
    scope = set(issue_types) if issue_types else set(ISSUE_TYPES)

    # Failed attempts are retried on every scan; they carry no decision worth keeping.
    conn.execute("DELETE FROM suggestions WHERE status = 'needs_review' AND source LIKE '%:failed' "
                 f"AND issue_type IN ({','.join('?' * len(scope))})", list(scope))

    issues = detect_issues(conn, scope)
    live = {i.key for i in issues}

    existing = conn.execute("SELECT id, device_id, issue_type, field, current_value, status FROM suggestions").fetchall()
    known = {(r["device_id"], r["issue_type"], r["field"], r["current_value"] or "")
             for r in existing if r["status"] != "superseded"}
    stale_ids = [r["id"] for r in existing if r["status"] in OPEN and r["issue_type"] in scope
                 and (r["device_id"], r["issue_type"], r["field"], r["current_value"] or "") not in live]
    now = utcnow()
    for sid in stale_ids:
        conn.execute("UPDATE suggestions SET status='superseded', decided_at=?, "
                     "decision_note='Issue no longer present at rescan' WHERE id=?", (now, sid))

    fresh = [i for i in issues if i.key not in known]

    # One model call per distinct value for pure mappings; one per record otherwise.
    work: dict[tuple, Issue] = {}
    for i in fresh:
        work.setdefault(i.cache_key or ("row", *i.key), i)
    keys = list(work)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        outcomes = dict(zip(keys, pool.map(lambda k: _ask(provider, work[k]), keys), strict=True))

    created: dict[str, int] = {}
    failures = 0
    for i in fresh:
        o = outcomes[i.cache_key or ("row", *i.key)]
        if o.validated:
            v = o.validated
            status = "pending" if v.suggested_value is not None else "needs_review"
            value, reason, conf, note, source = v.suggested_value, v.reason, v.confidence, v.note, provider.name
        else:
            failures += 1
            status, value, conf, source = "needs_review", None, "low", f"{provider.name}:failed"
            reason = (f"{i.issue_type.replace('_', ' ').capitalize()} detected on {i.asset_tag}, but no automatic "
                      "suggestion is available. Review manually or rescan to retry.")
            note = o.failure
        conn.execute(
            "INSERT INTO suggestions (device_id, asset_tag, issue_type, field, current_value, suggested_value, reason, "
            "confidence, status, source, validation_note, context, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (i.device_id, i.asset_tag, i.issue_type, i.field, i.current_value, value, reason, conf, status,
             source, note, json.dumps(i.context, ensure_ascii=False), now))
        created[i.issue_type] = created.get(i.issue_type, 0) + 1
    conn.commit()
    return {"provider": provider.name, "issues_detected": len(issues), "suggestions_created": len(fresh),
            "already_known": len(issues) - len(fresh), "superseded": len(stale_ids), "ai_failures": failures,
            "created_by_type": dict(sorted(created.items()))}


def list_suggestions(conn: sqlite3.Connection, *, status: str | None, issue_type: str | None,
                     device_id: int | None, page: int, page_size: int) -> dict:
    where, params = [], []
    if status == "open":
        where.append("status IN ('pending','needs_review')")
    elif status and status != "all":
        where.append("status = ?")
        params.append(status)
    if issue_type:
        where.append("issue_type = ?")
        params.append(issue_type)
    if device_id:
        where.append("device_id = ?")
        params.append(device_id)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM suggestions {clause}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM suggestions {clause} ORDER BY "
        "CASE status WHEN 'pending' THEN 0 WHEN 'needs_review' THEN 1 ELSE 2 END, "
        "CASE confidence WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, id LIMIT ? OFFSET ?",
        [*params, page_size, (page - 1) * page_size]).fetchall()
    return {"items": [_out(r) for r in rows], "total": total, "page": page, "page_size": page_size,
            "pages": max(1, math.ceil(total / page_size))}


def get_suggestion(conn: sqlite3.Connection, sid: int) -> dict:
    r = conn.execute("SELECT * FROM suggestions WHERE id = ?", (sid,)).fetchone()
    if r is None:
        raise dev.NotFound(f"Suggestion {sid} not found")
    return _out(r)


def approve(conn: sqlite3.Connection, sid: int, value: str | None = None, note: str | None = None) -> dict:
    s = get_suggestion(conn, sid)
    if s["status"] not in OPEN:
        raise dev.Conflict(f"Suggestion {sid} is already {s['status']}")
    value = value.strip() if value and value.strip() else None
    if value is None and s["suggested_value"] is None:
        raise dev.ValidationFailed({"value": "This item has no proposed value. Supply `value` to apply a "
                                             "human-entered correction, or reject it."})
    new = value if value is not None else s["suggested_value"]
    source = "ai_suggestion" if (value is None or value == s["suggested_value"]) else "manual_override"

    device = dev.get_device(conn, s["device_id"])
    if not _same(device[s["field"]], s["current_value"]):
        conn.execute("UPDATE suggestions SET status='superseded', decided_at=?, "
                     "decision_note='Record changed after this suggestion was made' WHERE id=?", (utcnow(), sid))
        conn.commit()
        raise dev.Conflict("The record changed after this suggestion was generated; it has been marked "
                           "superseded. Rescan to get a fresh suggestion.")
    try:
        dev.apply_changes(conn, s["device_id"], {s["field"]: new}, source=source, suggestion_id=sid, commit=False)
        applied = dev.get_device(conn, s["device_id"])[s["field"]]
        conn.execute("UPDATE suggestions SET status='approved', applied_value=?, decision_note=?, decided_at=? "
                     "WHERE id=?", (None if applied is None else str(applied), note, utcnow(), sid))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return get_suggestion(conn, sid)


def reject(conn: sqlite3.Connection, sid: int, note: str | None = None) -> dict:
    s = get_suggestion(conn, sid)
    if s["status"] not in OPEN:
        raise dev.Conflict(f"Suggestion {sid} is already {s['status']}")
    conn.execute("UPDATE suggestions SET status='rejected', decision_note=?, decided_at=? WHERE id=?",
                 (note, utcnow(), sid))
    conn.commit()
    return get_suggestion(conn, sid)
