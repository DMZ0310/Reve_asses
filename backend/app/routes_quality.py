from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request

from . import quality
from . import suggestions as sg
from .schemas import (
    ApproveRequest,
    IssueType,
    RejectRequest,
    ScanRequest,
    ScanResult,
    SuggestionList,
    SuggestionOut,
)

router = APIRouter(tags=["data quality"])


def _conn(request: Request):
    from .main import get_conn
    yield from get_conn(request)


@router.get("/quality/report")
def quality_report(request: Request, conn=Depends(_conn)):
    """Live detection counts (no AI involved, nothing stored)."""
    return {**quality.report(conn), "ai_provider": request.app.state.provider.name}


@router.post("/quality/scan", response_model=ScanResult)
def quality_scan(request: Request, body: ScanRequest | None = None, conn=Depends(_conn)):
    """Detect issues, ask the AI provider for suggestions, store them for review.
    Device records are NOT modified."""
    s = request.app.state
    return sg.scan(conn, s.provider, body.issue_types if body else None, workers=s.settings.ai_workers)


@router.get("/suggestions", response_model=SuggestionList)
def list_suggestions(
    status: Literal["open", "all", "pending", "needs_review", "approved", "rejected", "superseded"] | None = "open",
    issue_type: IssueType | None = None,
    device_id: int | None = Query(None, ge=1),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    conn=Depends(_conn),
):
    return sg.list_suggestions(conn, status=status, issue_type=issue_type, device_id=device_id,
                               page=page, page_size=page_size)


@router.get("/suggestions/{suggestion_id}", response_model=SuggestionOut)
def get_suggestion(suggestion_id: int, conn=Depends(_conn)):
    return sg.get_suggestion(conn, suggestion_id)


@router.post("/suggestions/{suggestion_id}/approve", response_model=SuggestionOut)
def approve(suggestion_id: int, body: ApproveRequest | None = None, conn=Depends(_conn)):
    body = body or ApproveRequest()
    return sg.approve(conn, suggestion_id, body.value, body.note)


@router.post("/suggestions/{suggestion_id}/reject", response_model=SuggestionOut)
def reject(suggestion_id: int, body: RejectRequest | None = None, conn=Depends(_conn)):
    return sg.reject(conn, suggestion_id, body.note if body else None)
