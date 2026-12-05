import pytest


def test_import_loads_all_rows_unchanged(client):
    assert client.get("/summary").json()["total_devices"] == 300
    d = client.get("/devices?q=AD-1003").json()["items"][0]
    assert d["country"] == "DE" and d["country_norm"] == "Germany"      # raw preserved, derived helper added
    assert client.get("/devices?q=AD-1049").json()["items"][0]["serial_number"] is None


def test_pagination(client):
    r = client.get("/devices?page=2&page_size=100").json()
    assert (r["total"], r["pages"], r["page"], len(r["items"])) == (300, 3, 2, 100)
    assert client.get("/devices?page=3&page_size=100").json()["items"][-1]["asset_tag"] == "AD-1300"
    assert client.get("/devices?page=99").json()["items"] == []


@pytest.mark.parametrize("qs", ["page=0", "page_size=0", "page_size=500", "sort=password", "order=sideways"])
def test_bad_query_params_return_422(client, qs):
    assert client.get(f"/devices?{qs}").status_code == 422


def test_filters_use_normalized_values(client):
    de = client.get("/devices?country=Germany&page_size=200").json()
    raw = {d["country"] for d in de["items"]}
    assert {"Germany", "DE", "germany", "Deutschland"} <= raw        # spelling variants all matched
    assert de["total"] == 62
    assert client.get("/devices?status=In Use&page_size=1").json()["total"] == 185 + 4 + 3 + 1 + 5 + 5
    assert client.get("/devices?device_type=MONITOR").json()["total"] == 27
    both = client.get("/devices?country=Germany&device_type=laptop").json()["total"]
    assert 0 < both < de["total"]


def test_search_and_escaping(client):
    assert client.get("/devices?q=thinkpad").json()["total"] > 10
    assert client.get("/devices?q=Sofia Walker").json()["total"] >= 1
    assert client.get("/devices?q=%25").json()["total"] == 0          # '%' is literal, not a wildcard
    assert client.get("/devices?q=zzz-no-such-thing").json() == {
        "items": [], "total": 0, "page": 1, "page_size": 25, "pages": 1}


def test_sorting_dates_and_cost(client):
    asc = client.get("/devices?sort=cost&order=asc&page_size=200").json()["items"]
    costs = [d["cost"] for d in asc if d["cost"] is not None]
    assert costs == sorted(costs)
    last_page = client.get("/devices?sort=cost&order=asc&page=2&page_size=200").json()["items"]
    assert last_page[-1]["cost"] is None                               # nulls always last
    desc = client.get("/devices?sort=purchase_date&order=desc&page_size=5").json()["items"]
    assert desc[0]["purchase_date"] >= desc[-1]["purchase_date"] or "/" in desc[0]["purchase_date"]
    first = client.get("/devices?sort=asset_tag&order=desc&page_size=1").json()["items"][0]
    assert first["asset_tag"] == "AD-1300"


def test_get_one_and_404(client):
    assert client.get("/devices/1").json()["asset_tag"] == "AD-1001"
    r = client.get("/devices/99999")
    assert r.status_code == 404 and "not found" in r.json()["detail"]
    assert client.get("/devices/abc").status_code == 422


def test_summary_counts_consistent(client):
    s = client.get("/summary").json()
    assert sum(s["by_status"].values()) == s["total_devices"] == sum(s["by_country"].values())
    assert s["by_country"]["Germany"] == 62                            # variants grouped
    assert "DE" not in s["by_country"] and "IN USE" not in s["by_status"]


def test_patch_updates_and_audits(client):
    r = client.patch("/devices/1", json={"assigned_to": "New Person", "cost": 1500, "country": "DE"})
    assert r.status_code == 200
    body = r.json()
    assert body["assigned_to"] == "New Person" and body["cost"] == 1500 and body["country"] == "Germany"
    h = client.get("/devices/1/history").json()
    assert {e["field"] for e in h} == {"assigned_to", "cost"}           # country was already Germany -> no-op
    assert all(e["source"] == "manual" for e in h)


@pytest.mark.parametrize("payload,field", [
    ({"country": "Atlantis"}, "country"),
    ({"status": "Exploded"}, "status"),
    ({"device_type": "toaster"}, "device_type"),
    ({"manufacturer": "Acme"}, "manufacturer"),
    ({"purchase_date": "22/07/2024"}, "purchase_date"),
    ({"purchase_date": "2024-02-30"}, "purchase_date"),
    ({"cost": -1}, "cost"),
    ({"asset_tag": "bad tag!"}, "asset_tag"),
    ({"serial_number": "ab"}, "serial_number"),
    ({"model": "  "}, "model"),
])
def test_patch_validation_errors(client, payload, field):
    r = client.patch("/devices/1", json=payload)
    assert r.status_code == 422 and field in r.json()["errors"]
    assert client.get("/devices/1/history").json() == []               # nothing written


def test_patch_rejects_empty_and_unknown_fields(client):
    assert client.patch("/devices/1", json={}).status_code == 422
    assert client.patch("/devices/1", json={"id": 5}).status_code == 422
    assert client.patch("/devices/99999", json={"model": "x"}).status_code == 404


def test_patch_cross_field_and_uniqueness(client):
    d = client.get("/devices/1").json()                                # purchase 2022-12-02
    r = client.patch("/devices/1", json={"warranty_end": "2022-01-01"})
    assert r.status_code == 422 and "before the purchase" in r.json()["errors"]["warranty_end"]
    assert client.patch("/devices/1", json={"asset_tag": "ad-1002"}).status_code == 409
    other = client.get("/devices/3").json()["serial_number"]
    assert client.patch("/devices/1", json={"serial_number": other.lower()}).status_code == 409
    assert client.get("/devices/1").json()["asset_tag"] == d["asset_tag"]


def test_editing_other_fields_of_a_record_with_existing_duplicate_is_allowed(client):
    # AD-1001 shares a serial with AD-1043 in the supplied data; unrelated edits must still work.
    assert client.patch("/devices/1", json={"model": "EliteBook 840 G10 (reviewed)"}).status_code == 200


def test_patch_nulls_optional_fields(client):
    assert client.patch("/devices/1", json={"assigned_to": None}).json()["assigned_to"] is None


def test_meta_exposes_vocabularies_and_health(client):
    m = client.get("/meta").json()
    assert "Germany" in m["countries"] and "In Use" in m["statuses"] and m["ai_provider"] == "mock"
    assert client.get("/health").json() == {"status": "ok"}
