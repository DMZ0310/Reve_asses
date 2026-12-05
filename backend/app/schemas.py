from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Confidence = Literal["high", "medium", "low"]
SuggestionStatus = Literal["pending", "needs_review", "approved", "rejected", "superseded"]

ISSUE_TYPES = (
    "missing_serial", "duplicate_serial", "duplicate_asset_tag", "warranty_before_purchase",
    "country_variant", "status_variant", "manufacturer_variant", "date_format", "invalid_cost",
)
IssueType = Literal[
    "missing_serial", "duplicate_serial", "duplicate_asset_tag", "warranty_before_purchase",
    "country_variant", "status_variant", "manufacturer_variant", "date_format", "invalid_cost",
]


class DeviceOut(BaseModel):
    id: int
    asset_tag: str
    serial_number: str | None
    device_type: str | None
    manufacturer: str | None
    model: str | None
    status: str | None
    assigned_to: str | None
    country: str | None
    purchase_date: str | None
    warranty_end: str | None
    cost: float | None
    # read-only, derived (used for filtering/summary; the raw values above are the record)
    country_norm: str | None = None
    status_norm: str | None = None
    manufacturer_norm: str | None = None


class DeviceUpdate(BaseModel):
    """Partial update. Only the fields sent are changed."""
    model_config = ConfigDict(extra="forbid")

    asset_tag: str | None = None
    serial_number: str | None = None
    device_type: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    status: str | None = None
    assigned_to: str | None = None
    country: str | None = None
    purchase_date: str | None = None
    warranty_end: str | None = None
    cost: float | None = None


class DeviceList(BaseModel):
    items: list[DeviceOut]
    total: int
    page: int
    page_size: int
    pages: int


class HistoryEntry(BaseModel):
    id: int
    device_id: int
    field: str
    old_value: str | None
    new_value: str | None
    source: str
    suggestion_id: int | None
    changed_at: str


class SuggestionOut(BaseModel):
    id: int
    device_id: int
    asset_tag: str
    issue_type: str
    field: str
    current_value: str | None
    suggested_value: str | None
    reason: str
    confidence: Confidence
    status: SuggestionStatus
    source: str
    validation_note: str | None
    context: dict | None = None
    applied_value: str | None
    decision_note: str | None
    created_at: str
    decided_at: str | None


class SuggestionList(BaseModel):
    items: list[SuggestionOut]
    total: int
    page: int
    page_size: int
    pages: int


class ScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issue_types: list[IssueType] | None = Field(default=None, description="Limit the scan; default = all types")


class ScanResult(BaseModel):
    provider: str
    issues_detected: int
    suggestions_created: int
    already_known: int
    superseded: int
    ai_failures: int
    created_by_type: dict[str, int]


class ApproveRequest(BaseModel):
    """`value` is only for suggestions the AI could not safely fill in (status needs_review):
    a human supplies the value, which goes through the same validation as a manual edit."""
    model_config = ConfigDict(extra="forbid")
    value: str | None = None
    note: str | None = Field(default=None, max_length=500)


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = Field(default=None, max_length=500)
