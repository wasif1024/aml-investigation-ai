import os
import re
from typing import Any

from aml_contracts.privacy import PiiProtector


def redact_trace(value: Any, protector: PiiProtector) -> Any:
    safe = protector.sanitize_payload(value)
    if isinstance(safe, dict):
        return {key: redact_trace(item, protector) for key, item in safe.items()}
    if isinstance(safe, list):
        return [redact_trace(item, protector) for item in safe]
    if isinstance(safe, tuple):
        return tuple(redact_trace(item, protector) for item in safe)
    if isinstance(safe, str):
        return re.sub(r"\[[A-Z]+_[a-f0-9]{16}\]", "[REDACTED]", safe)
    return safe


def langsmith_client_from_environment(protector: PiiProtector) -> Any | None:
    if os.environ.get("LANGSMITH_TRACING", "false").casefold() != "true":
        return None
    api_key = os.environ.get("LANGSMITH_API_KEY")
    if not api_key:
        raise RuntimeError("LangSmith tracing is enabled but LANGSMITH_API_KEY is unset")

    from langsmith import Client

    def redact(value: dict[str, Any]) -> dict[str, Any]:
        redacted = redact_trace(value, protector)
        if not isinstance(redacted, dict):
            raise TypeError("LangSmith trace payload must be a mapping")
        return redacted

    return Client(
        api_key=api_key,
        hide_inputs=redact,
        hide_outputs=redact,
        hide_metadata=redact,
    )
