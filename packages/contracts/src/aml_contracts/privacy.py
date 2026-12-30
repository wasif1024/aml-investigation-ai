import hashlib
import hmac
import html
import re
from collections.abc import Mapping
from typing import Any

_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_SSN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_PHONE = re.compile(r"(?<!\w)(?:\+?1[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)\d{3}[\s.-]\d{4}(?!\w)")
_TOKEN = re.compile(r"^\[[A-Z]+_[a-f0-9]{16}\]$")
_UNTRUSTED = re.compile(r"^<untrusted-data>\n(.*)\n</untrusted-data>$", re.DOTALL)

_SENSITIVE_FIELDS = {
    "name": "PERSON",
    "full_name": "PERSON",
    "first_name": "PERSON",
    "last_name": "PERSON",
    "customer_name": "PERSON",
    "beneficiary_name": "PERSON",
    "email": "EMAIL",
    "phone": "PHONE",
    "address": "ADDRESS",
    "customer_id": "CUSTOMER",
    "account_id": "ACCOUNT",
    "account_number": "ACCOUNT",
    "counterparty_id": "COUNTERPARTY",
    "tax_id": "TAX",
    "ssn": "TAX",
}
_UNTRUSTED_FIELDS = {"memo", "note", "notes", "free_text"}


class PrivacyViolation(ValueError):
    """Raised when raw personal data would cross a model boundary."""


class PiiProtector:
    def __init__(self, run_key: bytes, known_values: Mapping[str, str] | None = None):
        if len(run_key) < 32:
            raise ValueError("A run-scoped privacy key must contain at least 32 bytes")
        self._run_key = run_key
        self._known_values = {
            raw: category for raw, category in (known_values or {}).items() if raw
        }
        self._known_categories = {
            raw.strip().casefold(): category for raw, category in self._known_values.items()
        }
        # One compiled pattern, longest value first, matched as a whole token so an ID such
        # as "A001" is not cut out of a larger identifier such as "ALERT-R1-A001" (NFR-09).
        self._known_pattern = (
            re.compile(
                r"(?<![\w-])(?:"
                + "|".join(
                    re.escape(raw) for raw in sorted(self._known_values, key=len, reverse=True)
                )
                + r")(?![\w-])",
                re.IGNORECASE,
            )
            if self._known_values
            else None
        )

    def with_known_values(self, known_values: Mapping[str, str]) -> "PiiProtector":
        """Same run key, so tokens match, plus more raw values to redact from free text."""
        return PiiProtector(self._run_key, {**self._known_values, **known_values})

    def token(self, value: str, category: str = "PII") -> str:
        normalized = value.strip().casefold()
        digest = hmac.new(self._run_key, normalized.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"[{category}_{digest[:16]}]"

    def sanitize_text(self, value: str) -> str:
        sanitized = value
        if self._known_pattern is not None:
            sanitized = self._known_pattern.sub(
                lambda match: self.token(
                    match.group(), self._known_categories[match.group().strip().casefold()]
                ),
                sanitized,
            )
        protected: dict[str, str] = {}

        def hide_token(match: re.Match[str]) -> str:
            marker = f"__PII_TOKEN_{len(protected)}__"
            protected[marker] = match.group()
            return marker

        sanitized = re.sub(r"\[[A-Z]+_[a-f0-9]{16}\]", hide_token, sanitized)
        sanitized = _EMAIL.sub(lambda match: self.token(match.group(), "EMAIL"), sanitized)
        sanitized = _SSN.sub(lambda match: self.token(match.group(), "TAX"), sanitized)
        sanitized = _PHONE.sub(lambda match: self.token(match.group(), "PHONE"), sanitized)
        for marker, token in protected.items():
            sanitized = sanitized.replace(marker, token)
        return sanitized

    def sanitize_untrusted_text(self, value: str) -> str:
        safe = html.escape(self.sanitize_text(value), quote=False)
        return f"<untrusted-data>\n{safe}\n</untrusted-data>"

    def sanitize_payload(self, value: Any, field: str | None = None) -> Any:
        if field in _SENSITIVE_FIELDS:
            if value is None:
                return None
            if not isinstance(value, (str, int, float)):
                raise PrivacyViolation(f"Sensitive field {field!r} must be a scalar value")
            return self.token(str(value), _SENSITIVE_FIELDS[field])
        if isinstance(value, Mapping):
            return {
                key: self.sanitize_payload(item, str(key).casefold()) for key, item in value.items()
            }
        if isinstance(value, list):
            return [self.sanitize_payload(item, field) for item in value]
        if isinstance(value, tuple):
            return tuple(self.sanitize_payload(item, field) for item in value)
        if isinstance(value, str):
            if field in _UNTRUSTED_FIELDS:
                return self.sanitize_untrusted_text(value)
            return self.sanitize_text(value)
        return value

    def assert_clean(self, value: Any) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                field = str(key).casefold()
                if field in _SENSITIVE_FIELDS and item is not None:
                    if not isinstance(item, str) or not _TOKEN.fullmatch(item):
                        raise PrivacyViolation(
                            "Unredacted personal data detected at the model boundary"
                        )
                elif field in _UNTRUSTED_FIELDS and isinstance(item, str):
                    match = _UNTRUSTED.fullmatch(item)
                    if not match or self.sanitize_text(
                        html.unescape(match.group(1))
                    ) != html.unescape(match.group(1)):
                        raise PrivacyViolation(
                            "Unredacted personal data detected at the model boundary"
                        )
                else:
                    self.assert_clean(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self.assert_clean(item)
        elif callable(model_dump := getattr(value, "model_dump", None)):
            self.assert_clean(model_dump(mode="python"))
        elif isinstance(value, str) and self.sanitize_text(value) != value:
            raise PrivacyViolation("Unredacted personal data detected at the model boundary")
