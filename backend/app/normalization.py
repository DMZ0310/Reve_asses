"""Canonical vocabularies and alias tables for messy values.

Everything here is deterministic. It is used (a) to derive read-only helper
columns for filtering/sorting, (b) by the mock AI provider, and (c) to validate
anything the AI proposes: a suggestion must land inside these vocabularies.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

CANONICAL_COUNTRIES = (
    "Australia", "Canada", "France", "Germany", "India",
    "Netherlands", "Singapore", "Spain", "United Kingdom", "United States",
)
CANONICAL_STATUSES = ("In Use", "In Stock", "In Repair", "Retired")
CANONICAL_MANUFACTURERS = ("Apple", "Dell", "HP", "Lenovo", "Samsung")
DEVICE_TYPES = ("laptop", "phone", "monitor", "tablet")


def _key(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


@dataclass(frozen=True)
class Mapping:
    canonical: str
    confidence: str  # "high" | "medium"
    note: str = ""


def _build(table: dict[str, tuple[str, str, str]]) -> dict[str, Mapping]:
    return {_key(k): Mapping(*v) for k, v in table.items()}


_H = "high"
_M = "medium"

COUNTRY_ALIASES = _build({
    "germany": ("Germany", _H, ""), "de": ("Germany", _H, "ISO code"), "deutschland": ("Germany", _H, "German name"),
    "united states": ("United States", _H, ""), "us": ("United States", _H, "ISO code"),
    "u.s.": ("United States", _H, "abbreviation"), "usa": ("United States", _H, "abbreviation"),
    "united states of america": ("United States", _H, "long form"),
    "united kingdom": ("United Kingdom", _H, ""), "uk": ("United Kingdom", _H, "abbreviation"),
    "u.k.": ("United Kingdom", _H, "abbreviation"), "gb": ("United Kingdom", _H, "ISO code"),
    "great britain": ("United Kingdom", _M, "Great Britain is not strictly the UK"),
    "india": ("India", _H, ""), "in": ("India", _H, "ISO code"),
    "singapore": ("Singapore", _H, ""), "sg": ("Singapore", _H, "ISO code"),
    "france": ("France", _H, ""), "fr": ("France", _H, "ISO code"),
    "spain": ("Spain", _H, ""), "espana": ("Spain", _H, "Spanish name"), "españa": ("Spain", _H, "Spanish name"),
    "canada": ("Canada", _H, ""), "ca": ("Canada", _H, "ISO code"),
    "netherlands": ("Netherlands", _H, ""), "nl": ("Netherlands", _H, "ISO code"),
    "australia": ("Australia", _H, ""), "au": ("Australia", _H, "ISO code"),
})

STATUS_ALIASES = _build({
    "in use": ("In Use", _H, ""), "in-use": ("In Use", _H, "hyphenated"), "inuse": ("In Use", _H, "missing space"),
    "assigned": ("In Use", _M, "'Assigned' is treated as 'In Use'; confirm the device is actually in use"),
    "in stock": ("In Stock", _H, ""), "in-stock": ("In Stock", _H, "hyphenated"), "instock": ("In Stock", _H, "missing space"),
    "spare": ("In Stock", _M, "'Spare' is treated as 'In Stock'; confirm it is not reserved"),
    "in repair": ("In Repair", _H, ""), "under repair": ("In Repair", _H, "synonym"), "repair": ("In Repair", _H, "synonym"),
    "retired": ("Retired", _H, ""),
})

MANUFACTURER_ALIASES = _build({
    "apple": ("Apple", _H, ""), "dell": ("Dell", _H, ""), "dell inc": ("Dell", _H, "legal suffix"),
    "dell inc.": ("Dell", _H, "legal suffix"), "hp": ("HP", _H, ""), "hp inc": ("HP", _H, "legal suffix"),
    "hp inc.": ("HP", _H, "legal suffix"), "hewlett-packard": ("HP", _H, "former name"),
    "hewlett packard": ("HP", _H, "former name"), "lenovo": ("Lenovo", _H, ""),
    "lenovo group": ("Lenovo", _H, "legal suffix"), "samsung": ("Samsung", _H, ""),
})


def lookup(table: dict[str, Mapping], value: str | None) -> Mapping | None:
    if value is None or not str(value).strip():
        return None
    return table.get(_key(str(value)))


def normalize_country(value: str | None) -> str | None:
    m = lookup(COUNTRY_ALIASES, value)
    return m.canonical if m else None


def normalize_status(value: str | None) -> str | None:
    m = lookup(STATUS_ALIASES, value)
    return m.canonical if m else None


def normalize_manufacturer(value: str | None) -> str | None:
    m = lookup(MANUFACTURER_ALIASES, value)
    return m.canonical if m else None


# ---------------------------------------------------------------- dates
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DMY = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")


@dataclass(frozen=True)
class ParsedDate:
    iso: str
    was_iso: bool
    ambiguous: bool  # day and month could be swapped (both <= 12 and different)


def _valid(y: int, m: int, d: int) -> bool:
    try:
        date(y, m, d)
        return True
    except ValueError:
        return False


def parse_date(value: str | None) -> ParsedDate | None:
    """ISO (YYYY-MM-DD) or day-first (DD/MM/YYYY). Returns None if unparseable."""
    if value is None:
        return None
    s = str(value).strip()
    if m := _ISO.match(s):
        y, mo, d = map(int, m.groups())
        return ParsedDate(s, True, False) if _valid(y, mo, d) else None
    if m := _DMY.match(s):
        d, mo, y = map(int, m.groups())
        if _valid(y, mo, d):
            return ParsedDate(f"{y:04d}-{mo:02d}-{d:02d}", False, d <= 12 and mo <= 12 and d != mo)
    return None


def is_iso_date(value: str | None) -> bool:
    p = parse_date(value)
    return bool(p and p.was_iso)


# ---------------------------------------------------------------- serials
MISSING_SERIAL_TOKENS = {"", "n/a", "na", "none", "null", "unknown", "-", "tbd"}


def is_missing_serial(value: str | None) -> bool:
    return value is None or value.strip().lower() in MISSING_SERIAL_TOKENS


def serial_key(value: str) -> str:
    return re.sub(r"\s+", "", value).upper()


def derive_fields(rec: dict) -> dict:
    """Read-only helper columns (never shown as the record itself)."""
    p, w = parse_date(rec.get("purchase_date")), parse_date(rec.get("warranty_end"))
    return {
        "country_norm": normalize_country(rec.get("country")),
        "status_norm": normalize_status(rec.get("status")),
        "manufacturer_norm": normalize_manufacturer(rec.get("manufacturer")),
        "purchase_iso": p.iso if p else None,
        "warranty_iso": w.iso if w else None,
    }
