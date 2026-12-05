"""Thin HTTP client for the Asset Desk API. All errors surface as ApiError with a readable message."""
from __future__ import annotations

import os

import requests

DEFAULT_URL = os.getenv("API_URL", "http://localhost:8000")


class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None, errors: dict | None = None):
        super().__init__(message)
        self.status = status
        self.errors = errors or {}


class ApiClient:
    def __init__(self, base_url: str = DEFAULT_URL, timeout: float = 30, session: requests.Session | None = None):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.http = session or requests.Session()

    def _call(self, method: str, path: str, *, params: dict | None = None, json: dict | None = None,
              timeout: float | None = None):
        try:
            r = self.http.request(method, f"{self.base}{path}", params=_clean(params), json=json,
                                  timeout=timeout or self.timeout)
        except requests.Timeout:
            raise ApiError("The API took too long to respond. Try again.") from None
        except requests.ConnectionError:
            raise ApiError(f"Cannot reach the API at {self.base}. Is the backend running?") from None
        except requests.RequestException as e:
            raise ApiError(f"Request failed: {type(e).__name__}") from None
        if r.status_code >= 400:
            try:
                body = r.json()
            except ValueError:
                body = {}
            detail = body.get("detail", r.text[:200] or f"HTTP {r.status_code}")
            if isinstance(detail, list):  # FastAPI request validation
                detail = "; ".join(f"{'.'.join(map(str, d.get('loc', [])[1:]))}: {d.get('msg')}" for d in detail)
            raise ApiError(str(detail), r.status_code, body.get("errors"))
        return r.json()

    # devices
    def devices(self, **params): return self._call("GET", "/devices", params=params)
    def device(self, device_id: int): return self._call("GET", f"/devices/{device_id}")
    def update_device(self, device_id: int, changes: dict): return self._call("PATCH", f"/devices/{device_id}", json=changes)
    def history(self, device_id: int): return self._call("GET", f"/devices/{device_id}/history")
    def filters(self): return self._call("GET", "/devices/filters")
    def meta(self): return self._call("GET", "/meta")
    def summary(self): return self._call("GET", "/summary")
    # data quality
    def report(self): return self._call("GET", "/quality/report")
    def scan(self, issue_types: list[str] | None = None):
        return self._call("POST", "/quality/scan", json={"issue_types": issue_types}, timeout=300)
    def suggestions(self, **params): return self._call("GET", "/suggestions", params=params)
    def approve(self, sid: int, value: str | None = None, note: str | None = None):
        return self._call("POST", f"/suggestions/{sid}/approve", json={"value": value, "note": note})
    def reject(self, sid: int, note: str | None = None):
        return self._call("POST", f"/suggestions/{sid}/reject", json={"note": note})


def _clean(params: dict | None) -> dict | None:
    return {k: v for k, v in params.items() if v not in (None, "", "All")} if params else None
