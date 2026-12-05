"""Pure functions used by the UI (kept separate so they are unit-testable without Streamlit)."""
from __future__ import annotations

ISSUE_LABELS = {
    "missing_serial": "Missing serial number",
    "duplicate_serial": "Duplicate serial number",
    "duplicate_asset_tag": "Duplicate asset tag",
    "warranty_before_purchase": "Warranty ends before purchase",
    "country_variant": "Country spelling",
    "status_variant": "Status variant",
    "manufacturer_variant": "Manufacturer spelling",
    "date_format": "Date format",
    "invalid_cost": "Missing / negative cost",
}
CONFIDENCE_BADGE = {"high": ":green[● High]", "medium": ":orange[● Medium]", "low": ":red[● Low]"}
STATUS_LABEL = {"pending": "Awaiting decision", "needs_review": "Needs a human value", "approved": "Approved",
                "rejected": "Rejected", "superseded": "Superseded"}
SORT_FIELDS = ["asset_tag", "serial_number", "device_type", "manufacturer", "model", "status", "assigned_to",
               "country", "purchase_date", "warranty_end", "cost", "id"]
EDIT_FIELDS = ["asset_tag", "serial_number", "device_type", "manufacturer", "model", "status", "assigned_to",
               "country", "purchase_date", "warranty_end", "cost"]


def changed_fields(original: dict, edited: dict) -> dict:
    """Only send fields that actually changed; blank strings mean 'clear the value'."""
    out = {}
    for k, new in edited.items():
        old = original.get(k)
        if isinstance(new, str):
            new = new.strip()
            new = new if new != "" else None
        if k == "cost" and new is not None:
            new = float(new)
        if (old if old != "" else None) != new:
            out[k] = new
    return out


def page_range(page: int, pages: int) -> str:
    return f"Page {page} of {pages}"
