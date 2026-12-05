import pytest

from app.normalization import (
    is_missing_serial,
    normalize_country,
    normalize_manufacturer,
    normalize_status,
    parse_date,
)


@pytest.mark.parametrize("raw,expected", [
    ("DE", "Germany"), ("deutschland", "Germany"), ("U.K.", "United Kingdom"), ("GB", "United Kingdom"),
    ("us", "United States"), ("United States of America", "United States"), ("Espana", "Spain"),
    ("  germany ", "Germany"), ("Atlantis", None), ("", None), (None, None),
])
def test_country(raw, expected):
    assert normalize_country(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("IN USE", "In Use"), ("In-Use", "In Use"), ("instock", "In Stock"), ("Under repair", "In Repair"),
    ("assigned", "In Use"), ("Spare", "In Stock"), ("lost", None),
])
def test_status(raw, expected):
    assert normalize_status(raw) == expected


def test_manufacturer():
    assert normalize_manufacturer("Hewlett-Packard") == "HP"
    assert normalize_manufacturer("DELL") == "Dell"
    assert normalize_manufacturer("Acme") is None


def test_parse_date_formats():
    assert parse_date("2024-02-29").iso == "2024-02-29"
    assert parse_date("2023-02-29") is None                     # not a real date
    p = parse_date("22/07/2026")
    assert (p.iso, p.was_iso, p.ambiguous) == ("2026-07-22", False, False)
    assert parse_date("05/06/2022").ambiguous is True           # could be 5 June or 6 May
    assert parse_date("31/31/2022") is None
    assert parse_date("garbage") is None


@pytest.mark.parametrize("v", [None, "", "  ", "N/A", "unknown", "-"])
def test_missing_serial_tokens(v):
    assert is_missing_serial(v)
