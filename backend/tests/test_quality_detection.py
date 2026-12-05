from collections import Counter

from app.db import connect
from app.quality import detect_issues


def _issues(client, **kw):
    conn = connect(client.app.state.settings.database_path)
    try:
        return detect_issues(conn, **kw)
    finally:
        conn.close()


def test_every_required_issue_type_detected_in_small_dataset(small):
    c = Counter(i.issue_type for i in _issues(small))
    assert c == {
        "missing_serial": 1, "duplicate_serial": 2, "duplicate_asset_tag": 2, "warranty_before_purchase": 1,
        "country_variant": 3, "status_variant": 3, "manufacturer_variant": 1, "date_format": 2, "invalid_cost": 2,
    }


def test_duplicate_serial_is_case_insensitive_and_names_peers(small):
    dups = [i for i in _issues(small) if i.issue_type == "duplicate_serial"]
    assert {i.asset_tag for i in dups} == {"T-3", "T-4"}
    assert dups[0].context["also_used_by"][0]["asset_tag"] in {"T-3", "T-4"}


def test_duplicate_asset_tag_detected_even_though_db_allows_it(small):
    tags = [i for i in _issues(small) if i.issue_type == "duplicate_asset_tag"]
    assert len(tags) == 2 and {i.asset_tag for i in tags} == {"T-6"}


def test_warranty_before_purchase(small):
    (w,) = [i for i in _issues(small) if i.issue_type == "warranty_before_purchase"]
    assert w.asset_tag == "T-6" and w.context["days_before"] == 121


def test_real_dataset_counts(client):
    c = Counter(i.issue_type for i in _issues(client))
    assert c["missing_serial"] == 12
    assert c["duplicate_serial"] == 16            # 8 shared serials x 2 records
    assert c["warranty_before_purchase"] == 9
    assert c["date_format"] == 15
    assert c["duplicate_asset_tag"] == 0          # none in this file; covered by the small dataset
    assert c["invalid_cost"] == 3
    assert c["country_variant"] > 0 and c["status_variant"] > 0


def test_clean_values_are_not_flagged(small):
    flagged = {(i.asset_tag, i.issue_type) for i in _issues(small)}
    assert ("T-1", "country_variant") not in flagged and not any(t == "T-1" for t, _ in flagged)


def test_issue_type_filter(small):
    only = _issues(small, issue_types={"missing_serial"})
    assert [i.issue_type for i in only] == ["missing_serial"]


def test_report_endpoint_is_read_only(small):
    before = small.get("/devices?page_size=50").json()
    rep = small.get("/quality/report").json()
    assert rep["total_issues"] == 17 and rep["ai_provider"] == "mock"
    assert small.get("/devices?page_size=50").json() == before
    assert small.get("/suggestions?status=all").json()["total"] == 0
