import pytest
import requests

from api_client import ApiClient, ApiError
from helpers import changed_fields


def test_changed_fields_only_sends_differences():
    original = {"model": "T14", "assigned_to": None, "cost": 100.0, "country": "DE"}
    edited = {"model": "T14", "assigned_to": "  ", "cost": "100", "country": "Germany"}
    assert changed_fields(original, edited) == {"country": "Germany"}
    assert changed_fields(original, {"assigned_to": "Ann"}) == {"assigned_to": "Ann"}
    assert changed_fields({"assigned_to": "Ann"}, {"assigned_to": ""}) == {"assigned_to": None}   # clearing
    assert changed_fields(original, {"cost": "250.5"}) == {"cost": 250.5}


def test_changed_fields_bad_cost_raises():
    with pytest.raises(ValueError):
        changed_fields({"cost": 1.0}, {"cost": "abc"})


class FakeResp:
    def __init__(self, status, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession:
    def __init__(self, result):
        self.result, self.calls = result, []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def api(result):
    s = FakeSession(result)
    return ApiClient("http://x/", session=s), s


def test_params_are_cleaned_of_all_and_blank():
    c, s = api(FakeResp(200, {"items": []}))
    c.devices(q="", country="All", status="In Use", page=2)
    assert s.calls[0][2]["params"] == {"status": "In Use", "page": 2}
    assert s.calls[0][1] == "http://x/devices"


@pytest.mark.parametrize("exc,fragment", [
    (requests.ConnectionError(), "Cannot reach the API"),
    (requests.Timeout(), "too long"),
    (requests.RequestException(), "Request failed"),
])
def test_network_errors_become_friendly_api_errors(exc, fragment):
    c, _ = api(exc)
    with pytest.raises(ApiError, match=fragment):
        c.summary()


def test_http_errors_carry_status_and_field_errors():
    c, _ = api(FakeResp(422, {"detail": "country: bad", "errors": {"country": "bad"}}))
    with pytest.raises(ApiError) as e:
        c.update_device(1, {"country": "x"})
    assert e.value.status == 422 and e.value.errors == {"country": "bad"}
    c, _ = api(FakeResp(422, {"detail": [{"loc": ["query", "page"], "msg": "must be >= 1"}]}))
    with pytest.raises(ApiError, match="page: must be >= 1"):
        c.devices(page=0)
    c, _ = api(FakeResp(500, None, text="Internal Server Error"))
    with pytest.raises(ApiError, match="Internal Server Error"):
        c.summary()
