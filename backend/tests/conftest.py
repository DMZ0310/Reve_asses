import csv
import warnings

import pytest
from fastapi.testclient import TestClient

from app.ai.providers import MockProvider
from app.config import Settings
from app.main import create_app

warnings.filterwarnings("ignore")

HEADER = ["asset_tag", "serial_number", "device_type", "manufacturer", "model", "status",
          "assigned_to", "country", "purchase_date", "warranty_end", "cost"]


def write_csv(path, rows):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerows(rows)


def make_client(tmp_path, rows=None, provider=None, csv_source=None):
    """Client on a fresh temp DB. `rows=None` uses the real supplied CSV."""
    from pathlib import Path
    csv_path = csv_source or str(Path(__file__).resolve().parent.parent / "data" / "devices.csv")
    if rows is not None:
        csv_path = str(tmp_path / "devices.csv")
        write_csv(csv_path, rows)
    settings = Settings(database_path=str(tmp_path / "t.db"), csv_path=csv_path)
    return TestClient(create_app(settings, provider=provider or MockProvider()))


@pytest.fixture()
def client(tmp_path):
    with make_client(tmp_path) as c:
        yield c


@pytest.fixture()
def small(tmp_path):
    """Tiny hand-built dataset where every issue type is present exactly once."""
    rows = [
        # tag, serial, type, mfr, model, status, user, country, purchase, warranty, cost
        ["T-1", "SER00001", "laptop", "HP", "EliteBook", "In Use", "Ann", "Germany", "2023-01-10", "2026-01-10", "1000"],
        ["T-2", "", "laptop", "Dell", "Latitude", "In Stock", "", "DE", "2023-02-01", "2026-02-01", "900"],      # missing serial + country alias
        ["T-3", "DUP00001", "phone", "Samsung", "Galaxy", "in use", "Bob", "United States", "2023-03-01", "2025-03-01", "500"],
        ["T-4", "dup00001", "monitor", "Dell Inc.", "U2723", "Retired", "", "US", "2023-03-05", "2025-03-05", "300"],  # dup serial (case) + mfr alias
        ["T-5", "SER00005", "laptop", "Lenovo", "T14", "Assigned", "Cy", "Atlantis", "05/06/2022", "2025-06-05", "1200"],  # ambiguous status/ unknown country / dmy date
        ["T-6", "SER00006", "tablet", "Apple", "iPad", "Spare", "", "France", "2024-05-01", "2024-01-01", "-5"],   # warranty<purchase, negative cost
        ["T-6", "SER00007", "tablet", "Apple", "iPad", "In Repair", "", "France", "2024-05-01", "2026-05-01", ""],  # duplicate asset tag + missing cost
        ["T-8", "SER00008", "laptop", "HP", "ProBook", "In Use", "Di", "Spain", "22/07/2024", "2027-07-22", "1100"],  # unambiguous dmy
    ]
    with make_client(tmp_path, rows) as c:
        yield c


class FakeProvider:
    """Scriptable provider for failure-mode tests."""
    name = "fake"

    def __init__(self, fn):
        self.fn = fn

    def suggest(self, issue):
        return self.fn(issue)
