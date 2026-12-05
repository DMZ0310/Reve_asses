"""Drive the real Streamlit script with a fake API (no network, no backend needed)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import api_client

APP = str(Path(__file__).resolve().parent.parent / "app.py")

DEVICE = {"id": 1, "asset_tag": "AD-1", "serial_number": "S1", "device_type": "laptop", "manufacturer": "HP",
          "model": "X", "status": "In Use", "assigned_to": None, "country": "DE", "purchase_date": "2024-01-01",
          "warranty_end": "2027-01-01", "cost": 10.0, "country_norm": "Germany", "status_norm": "In Use",
          "manufacturer_norm": "HP"}


def suggestion(sid, status, value="Germany", **kw):
    return {"id": sid, "device_id": 1, "asset_tag": "AD-1", "issue_type": "country_variant", "field": "country",
            "current_value": "DE", "suggested_value": value, "reason": "ISO code", "confidence": "high",
            "status": status, "source": "mock", "validation_note": None, "context": None, "applied_value": None,
            "decision_note": None, "created_at": "t", "decided_at": None, **kw}


class FakeApi:
    devices_result = {"items": [DEVICE], "total": 1, "page": 1, "page_size": 25, "pages": 1}
    suggestion_items = [suggestion(1, "pending")]
    fail = None
    calls = []

    def __init__(self, *a, **k): pass

    def _maybe_fail(self):
        if FakeApi.fail:
            raise api_client.ApiError(FakeApi.fail)

    def summary(self):
        self._maybe_fail()
        return {"total_devices": 1, "by_status": {"In Use": 1}, "by_country": {"Germany": 1},
                "by_device_type": {"laptop": 1}, "note": "n"}

    def report(self): return {"total_issues": 1, "by_type": {"country_variant": 1}, "devices_affected": 1, "ai_provider": "mock"}
    def filters(self): return {"countries": ["Germany"], "statuses": ["In Use"], "manufacturers": ["HP"], "device_types": ["laptop"]}
    def meta(self): return {"countries": ["Germany"], "statuses": ["In Use"], "manufacturers": ["HP"], "device_types": ["laptop"], "ai_provider": "mock"}

    def devices(self, **p):
        self._maybe_fail()
        return FakeApi.devices_result

    def suggestions(self, **p):
        self._maybe_fail()
        items = FakeApi.suggestion_items
        return {"items": items, "total": len(items), "page": 1, "page_size": 10, "pages": 1}

    def approve(self, sid, value=None, note=None): FakeApi.calls.append(("approve", sid, value)); return {}
    def reject(self, sid, note=None): FakeApi.calls.append(("reject", sid)); return {}
    def scan(self, *a): return {"suggestions_created": 1, "already_known": 0, "superseded": 0, "ai_failures": 0}


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(api_client, "ApiClient", FakeApi)
    FakeApi.fail, FakeApi.calls = None, []
    FakeApi.devices_result = {"items": [DEVICE], "total": 1, "page": 1, "page_size": 25, "pages": 1}
    FakeApi.suggestion_items = [suggestion(1, "pending")]


def run(page):
    at = AppTest.from_file(APP, default_timeout=20).run()
    if page != "Dashboard":
        at.sidebar.radio[0].set_value(page).run()
    return at


def test_dashboard_renders_metrics():
    at = run("Dashboard")
    assert not at.exception and ("Devices", "1") in [(m.label, m.value) for m in at.metric]


def test_api_down_shows_error_not_traceback():
    FakeApi.fail = "Cannot reach the API at http://api:8000. Is the backend running?"
    for page in ("Dashboard", "Devices", "AI review"):
        at = run(page)
        assert not at.exception, page
        assert any("Cannot reach the API" in e.value for e in at.error), page


def test_devices_empty_state():
    FakeApi.devices_result = {"items": [], "total": 0, "page": 1, "page_size": 25, "pages": 1}
    at = run("Devices")
    assert any("No devices match" in i.value for i in at.info)


def test_approve_calls_api_with_suggestion_id():
    at = run("AI review")
    next(b for b in at.button if "Approve" in b.label).click().run()
    assert FakeApi.calls == [("approve", 1, None)]
    assert any("Approved" in s.value for s in at.success)


def test_reject_calls_reject_only():
    at = run("AI review")
    next(b for b in at.button if "Reject" in b.label).click().run()
    assert FakeApi.calls == [("reject", 1)]


def test_needs_review_requires_a_human_value():
    FakeApi.suggestion_items = [suggestion(2, "needs_review", value=None, issue_type="missing_serial")]
    at = run("AI review")
    apply_btn = next(b for b in at.button if "Apply my value" in b.label)
    assert apply_btn.disabled                                   # no approve-without-value path in the UI
    at.text_input(key="val_2").set_value("NEWSERIAL1").run()
    next(b for b in at.button if "Apply my value" in b.label).click().run()
    assert FakeApi.calls == [("approve", 2, "NEWSERIAL1")]


def test_decided_items_have_no_action_buttons():
    FakeApi.suggestion_items = [suggestion(3, "approved", applied_value="Germany", decided_at="t")]
    at = run("AI review")
    assert not [b for b in at.button if "Approve" in b.label or "Reject" in b.label]
