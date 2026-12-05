import pytest

from app.ai.validation import SuggestionRejected, parse_model_json, validate_suggestion
from app.quality import Issue


def issue(t, field, current, **ctx):
    return Issue(1, "T-1", t, field, current, ctx)


def ok(**kw):
    return {"suggested_value": None, "reason": "because reasons", "confidence": "high", **kw}


def test_valid_country_suggestion_passes():
    v = validate_suggestion(issue("country_variant", "country", "DE"), ok(suggested_value="Germany"))
    assert (v.suggested_value, v.confidence) == ("Germany", "high")


@pytest.mark.parametrize("raw", [
    ok(suggested_value="Deutschland"),                 # not a canonical value
    ok(suggested_value="DE"),                          # identical to current
    {"suggested_value": "Germany", "confidence": "high"},                 # missing reason
    ok(suggested_value="Germany", confidence="certain"),                  # bad enum
    ok(suggested_value="Germany", extra_field="x"),                       # unknown key
    ok(suggested_value="Germany", reason="x"),                            # reason too short
    ok(suggested_value="Germany", reason="y" * 400),                      # reason too long
    ok(suggested_value=123),                                              # wrong type
    "not a dict",
])
def test_bad_country_output_is_rejected(raw):
    with pytest.raises(SuggestionRejected):
        validate_suggestion(issue("country_variant", "country", "DE"), raw)


def test_status_and_manufacturer_vocabularies_enforced():
    with pytest.raises(SuggestionRejected):
        validate_suggestion(issue("status_variant", "status", "assigned"), ok(suggested_value="Assigned"))
    with pytest.raises(SuggestionRejected):
        validate_suggestion(issue("manufacturer_variant", "manufacturer", "hp"), ok(suggested_value="Hewlett"))
    assert validate_suggestion(issue("manufacturer_variant", "manufacturer", "hp"), ok(suggested_value="HP")).suggested_value == "HP"


def test_date_must_be_a_pure_reformat():
    i = issue("date_format", "purchase_date", "22/07/2024")
    assert validate_suggestion(i, ok(suggested_value="2024-07-22")).suggested_value == "2024-07-22"
    with pytest.raises(SuggestionRejected, match="would change the date"):
        validate_suggestion(i, ok(suggested_value="2024-08-22"))
    with pytest.raises(SuggestionRejected):
        validate_suggestion(i, ok(suggested_value="July 22 2024"))


def test_ambiguous_date_confidence_is_capped():
    i = issue("date_format", "purchase_date", "05/06/2022", ambiguous_day_month=True)
    v = validate_suggestion(i, ok(suggested_value="2022-06-05", confidence="high"))
    assert v.confidence == "medium" and "cannot be proven" in v.note


@pytest.mark.parametrize("t,f,cur", [
    ("missing_serial", "serial_number", None),
    ("duplicate_serial", "serial_number", "ABC12345"),
    ("duplicate_asset_tag", "asset_tag", "AD-1"),
    ("warranty_before_purchase", "warranty_end", "2020-01-01"),
    ("invalid_cost", "cost", "-5.0"),
])
def test_values_for_review_only_issues_are_always_discarded(t, f, cur):
    """The model must never be able to invent a serial, tag, date or price."""
    v = validate_suggestion(issue(t, f, cur), ok(suggested_value="INVENTED999", confidence="high"))
    assert v.suggested_value is None and v.confidence == "low" and "discarded" in v.note


def test_null_value_is_a_valid_safe_answer():
    v = validate_suggestion(issue("country_variant", "country", "Atlantis"),
                            ok(suggested_value=None, confidence="low", reason="unknown country"))
    assert v.suggested_value is None


def test_control_characters_stripped_from_reason():
    v = validate_suggestion(issue("missing_serial", "serial_number", None), ok(reason="line\x00one\x07 ok"))
    assert "\x00" not in v.reason and "\x07" not in v.reason


def test_parse_model_json():
    assert parse_model_json('{"a": 1}') == {"a": 1}
    assert parse_model_json('```json\n{"a": 1}\n```') == {"a": 1}
    for bad in ["sure! here you go", "[1,2]", "", '{"a": ']:
        with pytest.raises(SuggestionRejected):
            parse_model_json(bad)
