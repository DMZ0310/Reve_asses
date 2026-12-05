"""The human-approval contract: nothing changes without an explicit approve."""
import pytest

from app.ai.providers import ProviderTimeout
from tests.conftest import FakeProvider


def device_by_tag(c, tag, nth=0):
    return c.get(f"/devices?q={tag}&page_size=50").json()["items"][nth]


def suggestion(c, issue_type, tag, status="all"):
    items = c.get(f"/suggestions?status={status}&issue_type={issue_type}&page_size=100").json()["items"]
    return next(s for s in items if s["asset_tag"] == tag)


def snapshot(c):
    return c.get("/devices?page_size=200&sort=id").json()["items"]


def scan(c, **body):
    r = c.post("/quality/scan", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_scan_covers_every_issue_type_and_never_touches_records(small):
    before = snapshot(small)
    res = scan(small)
    assert res["issues_detected"] == res["suggestions_created"] == 17 and res["ai_failures"] == 0
    assert set(res["created_by_type"]) == {"missing_serial", "duplicate_serial", "duplicate_asset_tag",
                                           "warranty_before_purchase", "country_variant", "status_variant",
                                           "manufacturer_variant", "date_format", "invalid_cost"}
    assert snapshot(small) == before                                 # originals preserved
    assert small.get("/devices/1/history").json() == []


def test_fixable_vs_review_only_statuses(small):
    scan(small)
    ok = suggestion(small, "country_variant", "T-2")
    assert (ok["status"], ok["suggested_value"], ok["confidence"]) == ("pending", "Germany", "high")
    for t, tag in [("missing_serial", "T-2"), ("duplicate_serial", "T-3"), ("duplicate_asset_tag", "T-6"),
                   ("warranty_before_purchase", "T-6"), ("invalid_cost", "T-6")]:
        s = suggestion(small, t, tag)
        assert s["status"] == "needs_review" and s["suggested_value"] is None and s["reason"], t
    unknown = suggestion(small, "country_variant", "T-5")
    assert unknown["status"] == "needs_review" and unknown["suggested_value"] is None   # 'Atlantis' not guessed


def test_ambiguous_suggestions_are_medium_confidence(small):
    scan(small)
    assert suggestion(small, "status_variant", "T-5")["confidence"] == "medium"       # 'Assigned'
    d = suggestion(small, "date_format", "T-5")
    assert (d["suggested_value"], d["confidence"]) == ("2022-06-05", "medium")
    assert suggestion(small, "date_format", "T-8")["confidence"] == "high"           # 22/07 is unambiguous


def test_approve_applies_change_and_records_history(small):
    scan(small)
    s = suggestion(small, "country_variant", "T-2")
    r = small.post(f"/suggestions/{s['id']}/approve", json={"note": "checked"})
    assert r.status_code == 200
    body = r.json()
    assert (body["status"], body["applied_value"], body["decision_note"]) == ("approved", "Germany", "checked")
    d = device_by_tag(small, "T-2")
    assert d["country"] == "Germany" and d["country_norm"] == "Germany"
    (h,) = small.get(f"/devices/{d['id']}/history").json()
    assert (h["field"], h["old_value"], h["new_value"], h["source"], h["suggestion_id"]) == (
        "country", "DE", "Germany", "ai_suggestion", s["id"])


def test_approving_one_suggestion_changes_only_its_field(small):
    scan(small)
    before = device_by_tag(small, "T-3")
    small.post(f"/suggestions/{suggestion(small, 'status_variant', 'T-3')['id']}/approve")
    after = device_by_tag(small, "T-3")
    assert after["status"] == "In Use"
    assert {k: v for k, v in after.items() if k not in {"status", "status_norm"}} == \
           {k: v for k, v in before.items() if k not in {"status", "status_norm"}}


def test_reject_leaves_record_untouched_and_is_not_resurrected(small):
    scan(small)
    before = snapshot(small)
    s = suggestion(small, "country_variant", "T-2")
    r = small.post(f"/suggestions/{s['id']}/reject", json={"note": "wrong site"})
    assert r.json()["status"] == "rejected" and r.json()["decision_note"] == "wrong site"
    assert snapshot(small) == before and small.get("/devices/2/history").json() == []
    again = scan(small)
    assert again["suggestions_created"] == 0                         # a rejected idea is not re-proposed
    assert suggestion(small, "country_variant", "T-2")["status"] == "rejected"


def test_cannot_decide_twice(small):
    scan(small)
    sid = suggestion(small, "country_variant", "T-2")["id"]
    assert small.post(f"/suggestions/{sid}/approve").status_code == 200
    assert small.post(f"/suggestions/{sid}/approve").status_code == 409
    assert small.post(f"/suggestions/{sid}/reject").status_code == 409
    rid = suggestion(small, "status_variant", "T-3")["id"]
    small.post(f"/suggestions/{rid}/reject")
    assert small.post(f"/suggestions/{rid}/approve").status_code == 409
    assert device_by_tag(small, "T-3")["status"] == "in use"          # rejected fix never applied


def test_unknown_suggestion_404(small):
    assert small.post("/suggestions/999/approve").status_code == 404
    assert small.post("/suggestions/999/reject").status_code == 404
    assert small.get("/suggestions/999").status_code == 404


def test_needs_review_cannot_be_approved_without_a_human_value(small):
    scan(small)
    s = suggestion(small, "missing_serial", "T-2")
    r = small.post(f"/suggestions/{s['id']}/approve")
    assert r.status_code == 422 and "value" in r.json()["errors"]
    assert device_by_tag(small, "T-2")["serial_number"] is None
    assert suggestion(small, "missing_serial", "T-2")["status"] == "needs_review"   # still open


def test_human_supplied_value_is_validated_then_applied(small):
    scan(small)
    sid = suggestion(small, "missing_serial", "T-2")["id"]
    assert small.post(f"/suggestions/{sid}/approve", json={"value": "x"}).status_code == 422         # too short
    assert small.post(f"/suggestions/{sid}/approve", json={"value": "ser00001"}).status_code == 409  # used by T-1
    r = small.post(f"/suggestions/{sid}/approve", json={"value": "newser123"})
    assert r.status_code == 200 and r.json()["applied_value"] == "NEWSER123"
    d = device_by_tag(small, "T-2")
    assert d["serial_number"] == "NEWSER123"
    assert small.get(f"/devices/{d['id']}/history").json()[0]["source"] == "manual_override"


def test_failed_approval_leaves_everything_unchanged(small):
    scan(small)
    sid = suggestion(small, "warranty_before_purchase", "T-6")["id"]
    before = snapshot(small)
    r = small.post(f"/suggestions/{sid}/approve", json={"value": "2023-01-01"})   # still before purchase 2024-05-01
    assert r.status_code == 422
    assert snapshot(small) == before
    assert suggestion(small, "warranty_before_purchase", "T-6")["status"] == "needs_review"
    ok = small.post(f"/suggestions/{sid}/approve", json={"value": "2026-05-01"})
    assert ok.status_code == 200 and device_by_tag(small, "T-6")["warranty_end"] == "2026-05-01"


def test_duplicate_asset_tag_resolved_by_human_value(small):
    scan(small)
    sid = suggestion(small, "duplicate_asset_tag", "T-6")["id"]
    assert small.post(f"/suggestions/{sid}/approve", json={"value": "t-1"}).status_code == 409     # taken
    assert small.post(f"/suggestions/{sid}/approve", json={"value": "T-7"}).status_code == 200


def test_invalid_cost_requires_human_value(small):
    scan(small)
    sid = suggestion(small, "invalid_cost", "T-6")["id"]
    assert small.post(f"/suggestions/{sid}/approve", json={"value": "-3"}).status_code == 422
    assert small.post(f"/suggestions/{sid}/approve", json={"value": "abc"}).status_code == 422
    assert small.post(f"/suggestions/{sid}/approve", json={"value": "799.5"}).status_code == 200


def test_stale_suggestion_is_refused_and_superseded(small):
    scan(small)
    s = suggestion(small, "country_variant", "T-2")
    small.patch(f"/devices/{s['device_id']}", json={"country": "Spain"})          # someone edits meanwhile
    r = small.post(f"/suggestions/{s['id']}/approve")
    assert r.status_code == 409 and "changed" in r.json()["detail"]
    assert device_by_tag(small, "T-2")["country"] == "Spain"
    assert suggestion(small, "country_variant", "T-2")["status"] == "superseded"


def test_rescan_is_idempotent_and_supersedes_fixed_issues(small):
    scan(small)
    second = scan(small)
    assert (second["suggestions_created"], second["already_known"], second["superseded"]) == (0, 17, 0)
    small.patch("/devices/2", json={"country": "Germany"})                       # fixed by hand
    r = scan(small)
    assert r["superseded"] == 1 and r["suggestions_created"] == 0
    assert suggestion(small, "country_variant", "T-2")["status"] == "superseded"


def test_scan_can_be_limited_to_issue_types(small):
    r = scan(small, issue_types=["missing_serial", "duplicate_serial"])
    assert r["created_by_type"] == {"duplicate_serial": 2, "missing_serial": 1}
    assert small.post("/quality/scan", json={"issue_types": ["nonsense"]}).status_code == 422


def test_listing_filters_and_pagination(small):
    scan(small)
    assert small.get("/suggestions").json()["total"] == 17                        # default = open
    assert small.get("/suggestions?status=pending").json()["total"] == 8
    assert small.get("/suggestions?status=needs_review").json()["total"] == 9
    p = small.get("/suggestions?page=2&page_size=10").json()
    assert (p["pages"], len(p["items"])) == (2, 7)
    assert small.get("/suggestions?status=weird").status_code == 422
    assert small.get("/suggestions?device_id=2").json()["total"] == 2


def test_ai_failures_are_contained_and_retried(small):
    def boom(issue):
        raise ProviderTimeout("timed out")

    small.app.state.provider = FakeProvider(boom)
    r = scan(small)
    assert r["ai_failures"] == 17 and r["suggestions_created"] == 17
    items = small.get("/suggestions?page_size=100").json()["items"]
    assert all(i["status"] == "needs_review" and i["suggested_value"] is None for i in items)
    assert "AI unavailable" in items[0]["validation_note"]
    # provider recovers -> rescan replaces the failed placeholders with real suggestions
    from app.ai.providers import MockProvider
    small.app.state.provider = MockProvider()
    r2 = scan(small)
    assert r2["ai_failures"] == 0 and small.get("/suggestions?status=pending").json()["total"] == 8


def test_model_inventing_values_is_neutralised(small):
    def liar(issue):
        return {"suggested_value": "MADEUP12345" if issue.issue_type != "country_variant" else "Narnia",
                "reason": "trust me", "confidence": "high"}

    small.app.state.provider = FakeProvider(liar)
    scan(small)
    before = snapshot(small)
    assert suggestion(small, "missing_serial", "T-2")["suggested_value"] is None                # discarded
    assert "discarded" in suggestion(small, "missing_serial", "T-2")["validation_note"]
    bad = suggestion(small, "country_variant", "T-2")
    assert bad["suggested_value"] is None and "not an allowed country" in bad["validation_note"]
    assert small.get("/suggestions?status=pending").json()["items"] == []      # nothing unsafe reaches approval
    assert snapshot(small) == before


def test_garbage_model_output_becomes_needs_review(small):
    small.app.state.provider = FakeProvider(lambda issue: {"nonsense": True})
    r = scan(small)
    assert r["ai_failures"] == 17
    assert all(i["status"] == "needs_review" for i in small.get("/suggestions?page_size=100").json()["items"])


def test_real_dataset_end_to_end(client):
    r = scan(client)
    assert r["issues_detected"] == 139 and r["ai_failures"] == 0
    before = snapshot(client)
    pend = client.get("/suggestions?status=pending&page_size=100").json()
    for s in pend["items"][:10]:
        assert client.post(f"/suggestions/{s['id']}/approve").status_code == 200
    after = snapshot(client)
    assert sum(a != b for a, b in zip(before, after)) <= 10 and before != after
    assert client.get("/quality/report").json()["total_issues"] == 139 - 10        # each approval clears exactly one issue
