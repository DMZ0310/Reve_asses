"""Never trust model output. Everything the model returns is parsed, schema-checked and then
checked against the vocabulary / source data for the specific issue before a human ever sees it."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..normalization import parse_date
from ..quality import ALLOWED_VALUES, Issue

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class AISuggestion(BaseModel):
    """The structured JSON the model must return. Unknown keys are rejected."""
    model_config = ConfigDict(extra="forbid")

    suggested_value: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=3, max_length=300)
    confidence: Literal["high", "medium", "low"]


@dataclass
class Validated:
    suggested_value: str | None
    reason: str
    confidence: str
    note: str | None = None  # why we changed/discarded something; shown to the reviewer


class SuggestionRejected(Exception):
    """Raised when model output is unusable. The caller records a needs_review item instead."""


def parse_model_json(text: str) -> dict:
    """Accept bare JSON or JSON wrapped in a ```json fence; nothing else."""
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s).strip()
    try:
        data = json.loads(s)
    except json.JSONDecodeError as e:
        raise SuggestionRejected(f"not valid JSON ({e.msg})") from None
    if not isinstance(data, dict):
        raise SuggestionRejected("JSON root must be an object")
    return data


def validate_suggestion(issue: Issue, raw: dict) -> Validated:
    try:
        s = AISuggestion.model_validate(raw)
    except ValidationError as e:
        first = e.errors()[0]
        raise SuggestionRejected(f"schema check failed at '{'.'.join(map(str, first['loc'])) or 'root'}': {first['msg']}") from None

    reason = _CTRL.sub(" ", s.reason).strip()
    value = s.suggested_value.strip() if s.suggested_value and s.suggested_value.strip() else None

    if value is None:
        return Validated(None, reason, "low" if not issue.can_suggest_value else s.confidence)

    # Policy: some issue types can never be auto-filled, whatever the model says.
    if not issue.can_suggest_value:
        return Validated(None, reason, "low",
                         note=f"The model proposed '{value}' but a value cannot be derived safely for "
                              f"{issue.issue_type.replace('_', ' ')}; the proposal was discarded.")

    if value == (issue.current_value or ""):
        raise SuggestionRejected("suggested value is identical to the current value")

    if issue.field in ALLOWED_VALUES:
        if value not in ALLOWED_VALUES[issue.field]:
            raise SuggestionRejected(f"'{value}' is not an allowed {issue.field} value")
    elif issue.issue_type == "date_format":
        new, old = parse_date(value), parse_date(issue.current_value)
        if new is None or not new.was_iso:
            raise SuggestionRejected(f"'{value}' is not a valid YYYY-MM-DD date")
        if old is None:
            raise SuggestionRejected("source date cannot be parsed, so no re-format can be verified")
        if new.iso != old.iso:
            raise SuggestionRejected("suggested date does not match the digits of the original (would change the date)")
    else:  # defensive: unknown field policy
        raise SuggestionRejected(f"no validation rule for {issue.field}")

    conf = s.confidence
    note = None
    if issue.context.get("ambiguous_day_month") and conf == "high":
        conf, note = "medium", "Day and month are both <= 12, so DD/MM vs MM/DD cannot be proven; confidence capped at medium."
    return Validated(value, reason, conf, note)
