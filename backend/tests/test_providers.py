import json

import httpx
import pytest

from app.ai import providers
from app.ai.providers import MockProvider, ProviderError, ProviderTimeout, RemoteProvider, build_provider
from app.ai.validation import SuggestionRejected, validate_suggestion
from app.config import Settings
from app.quality import Issue

ISSUE = Issue(1, "T-1", "country_variant", "country", "DE", {})


def settings(**kw):
    base = dict(database_path=":memory:", llm_api_key="sk-test-secret", llm_api_url="http://llm.test/v1/chat",
                llm_model="m", llm_timeout_seconds=1, llm_max_retries=1, ai_mode="remote")
    return Settings(**{**base, **kw})


def remote(handler, **kw):
    return RemoteProvider(settings(**kw), httpx.Client(transport=httpx.MockTransport(handler)))


def chat(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(providers.time, "sleep", lambda s: None)


def test_remote_success_sends_key_and_data_only_prompt():
    seen = {}

    def handler(req: httpx.Request):
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return chat('```json\n{"suggested_value": "Germany", "reason": "ISO code DE is Germany", "confidence": "high"}\n```')

    out = remote(handler).suggest(ISSUE)
    assert validate_suggestion(ISSUE, out).suggested_value == "Germany"
    assert seen["auth"] == "Bearer sk-test-secret"
    assert seen["body"]["response_format"] == {"type": "json_object"} and seen["body"]["temperature"] == 0
    user = json.loads(seen["body"]["messages"][1]["content"])
    assert user["allowed_values"] and "Germany" in user["allowed_values"]
    assert "untrusted data" in seen["body"]["messages"][0]["content"]       # prompt-injection guard present


def test_timeout_is_retried_then_reported():
    calls = []

    def handler(req):
        calls.append(1)
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ProviderTimeout):
        remote(handler, llm_max_retries=2).suggest(ISSUE)
    assert len(calls) == 3


def test_server_error_retried_and_recovers():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(503) if len(calls) == 1 else chat('{"suggested_value": null, "reason": "no idea", "confidence": "low"}')

    assert remote(handler).suggest(ISSUE)["confidence"] == "low" and len(calls) == 2


def test_client_error_not_retried_and_key_not_leaked():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(401, json={"error": "bad key sk-test-secret"})

    with pytest.raises(ProviderError) as e:
        remote(handler).suggest(ISSUE)
    assert len(calls) == 1 and "sk-test-secret" not in str(e.value)


@pytest.mark.parametrize("content", ["Sorry, I can't help with that.", "[]", '{"suggested_value": "Germany"}'])
def test_unusable_output_is_rejected_by_parser_or_validator(content):
    out_or_exc = None
    try:
        out_or_exc = remote(lambda r: chat(content)).suggest(ISSUE)
    except SuggestionRejected:
        return
    with pytest.raises(SuggestionRejected):
        validate_suggestion(ISSUE, out_or_exc)


def test_unexpected_response_shape_rejected():
    with pytest.raises(SuggestionRejected):
        remote(lambda r: httpx.Response(200, json={"nope": 1})).suggest(ISSUE)
    with pytest.raises(SuggestionRejected):
        remote(lambda r: httpx.Response(200, text="<html>")).suggest(ISSUE)


def test_remote_without_key_falls_back_to_mock():
    assert isinstance(build_provider(settings(llm_api_key="")), MockProvider)
    assert isinstance(build_provider(settings(ai_mode="mock")), MockProvider)
    assert isinstance(build_provider(settings()), RemoteProvider)


def test_mock_refuses_to_guess():
    m = MockProvider()
    assert m.suggest(ISSUE)["suggested_value"] == "Germany"
    unknown = m.suggest(Issue(1, "T", "country_variant", "country", "Atlantis", {}))
    assert unknown["suggested_value"] is None and unknown["confidence"] == "low"
