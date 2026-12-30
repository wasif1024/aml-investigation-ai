"""OBS-01: agent traces reach LangSmith only after personal fields and free text are redacted.

Traces record more than the model sees: a tool's own run holds its raw output before the
privacy middleware sanitizes it, and an error holds the exception text. ``redact_trace``
therefore treats every trace payload as untrusted:

- personal fields and known names and IDs are tokenized, then every token is replaced by
  ``[REDACTED]``, so not even run-scoped tokens leave the system;
- free-text memos and notes, and any ``<untrusted-data>`` block, are removed entirely;
- JSON held inside a string, as tool outputs are, is parsed and redacted the same way.

The LangSmith client applies it through ``anonymizer``, the one hook that also covers run
errors as well as inputs, outputs and metadata.
"""

import json
import os
import re
from typing import Any

from aml_contracts.privacy import PiiProtector

REDACTED = "[REDACTED]"
REDACTED_TEXT = "[REDACTED FREE TEXT]"

_TOKEN = re.compile(r"\[[A-Z]+_[a-f0-9]{16}\]")
_UNTRUSTED_BLOCK = re.compile(r"<untrusted-data>.*?</untrusted-data>", re.DOTALL)
_FREE_TEXT_FIELDS = frozenset({"memo", "note", "notes", "free_text"})


def _redact_string(value: str, protector: PiiProtector) -> str:
    stripped = value.strip()
    if stripped[:1] in "{[":
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            pass
        else:
            if isinstance(parsed, dict | list):
                return json.dumps(redact_trace(parsed, protector), sort_keys=True)
    without_free_text = _UNTRUSTED_BLOCK.sub(REDACTED_TEXT, value)
    return _TOKEN.sub(REDACTED, protector.sanitize_text(without_free_text))


def redact_trace(value: Any, protector: PiiProtector, field: str | None = None) -> Any:
    """Redact one trace payload. ``protector`` should know the case's names and IDs."""
    if field in _FREE_TEXT_FIELDS and isinstance(value, str):
        return REDACTED_TEXT
    if isinstance(value, dict):
        tokenized = protector.sanitize_payload(
            {
                key: item
                for key, item in value.items()
                if str(key).casefold() not in _FREE_TEXT_FIELDS
            }
        )
        result = {}
        for key, item in value.items():
            name = str(key).casefold()
            if name in _FREE_TEXT_FIELDS:
                result[key] = REDACTED_TEXT if item is not None else None
            else:
                result[key] = redact_trace(tokenized[key], protector, name)
        return result
    if isinstance(value, list):
        return [redact_trace(item, protector, field) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_trace(item, protector, field) for item in value)
    if isinstance(value, str):
        return _redact_string(value, protector)
    return value


def trace_anonymizer(protector: PiiProtector):
    """The LangSmith ``anonymizer``: applied to inputs, outputs, metadata and errors."""

    def anonymize(value: dict[str, Any]) -> dict[str, Any]:
        redacted = redact_trace(value, protector)
        if not isinstance(redacted, dict):
            raise TypeError("LangSmith trace payload must be a mapping")
        return redacted

    return anonymize


def langsmith_client_from_environment(protector: PiiProtector) -> Any | None:
    if os.environ.get("LANGSMITH_TRACING", "false").casefold() != "true":
        return None
    api_key = os.environ.get("LANGSMITH_API_KEY")
    if not api_key:
        raise RuntimeError("LangSmith tracing is enabled but LANGSMITH_API_KEY is unset")

    from langsmith import Client

    return Client(api_key=api_key, anonymizer=trace_anonymizer(protector))
