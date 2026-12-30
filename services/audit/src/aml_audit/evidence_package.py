"""AUD-02: a case evidence package that reproduces the case history without database access.

The package holds the case, its alerts and transaction evidence, every investigation run,
state transition, draft version, review decision and SAR export, the approved model and
prompt/skill versions, the case's audit events and tool-call audit events, and one merged
timeline. Personal data is tokenized once over the whole package (EV-07). A SHA-256 digest
of the canonical package is embedded, and ``verify_evidence_package`` re-checks it and every
included audit entry's hash using only the package bytes.
"""

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, is_dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Protocol

from aml_contracts.privacy import PiiProtector, PrivacyViolation
from aml_phase1 import entry_digest

FORMAT_VERSION = 1
EXPORT_ROLES = frozenset({"auditor", "mlro"})


class EvidencePackageError(ValueError):
    """The package could not be built or did not verify."""


class CaseHistory(Protocol):
    def get(self, case_id: str) -> Any: ...

    def transitions(self, case_id: str) -> tuple[Mapping[str, Any], ...]: ...

    def runs(self, case_id: str) -> tuple[Any, ...]: ...


class ReviewHistory(Protocol):
    def versions(self, case_id: str) -> tuple[Any, ...]: ...

    def decisions(self, case_id: str) -> tuple[Any, ...]: ...

    def exports(self, case_id: str) -> tuple[Mapping[str, Any], ...]: ...


class AuditLog(Protocol):
    @property
    def entries(self) -> tuple[Any, ...]: ...

    def verify(self) -> bool: ...


@dataclass(frozen=True)
class EvidencePackage:
    case_id: str
    sha256: str
    json_bytes: bytes


@dataclass(frozen=True)
class PackageVerification:
    digest_ok: bool
    audit_entries_checked: int
    audit_entries_withheld: int
    audit_entries_ok: bool

    @property
    def ok(self) -> bool:
        return self.digest_ok and self.audit_entries_ok


def _plain(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {key: _plain(item) for key, item in asdict(value).items()}
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple | frozenset | set):
        items = [_plain(item) for item in value]
        return sorted(items) if isinstance(value, frozenset | set) else items
    if isinstance(value, Enum):
        return value.value
    return value


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _relates_to_case(payload: Mapping[str, Any], case_id: str, run_ids: set[str]) -> bool:
    return payload.get("case_id") == case_id or payload.get("run_id") in run_ids


def build_evidence_package(
    *,
    case_id: str,
    cases: CaseHistory,
    reviews: ReviewHistory,
    evidence: Mapping[str, Any],
    prompt_pins: Mapping[str, str],
    agent_models: Mapping[str, str],
    audit_log: AuditLog,
    tool_events: Iterable[Any],
    protector: PiiProtector,
    exported_by: str,
    role: str,
) -> EvidencePackage:
    """Build the package. ``protector`` must know the case's names and IDs (NFR-09)."""
    if role not in EXPORT_ROLES:
        raise EvidencePackageError("Only an auditor or the MLRO may export an evidence package")
    case = cases.get(case_id)
    if case is None:
        raise EvidencePackageError(f"Unknown case: {case_id}")
    runs = [_plain(run) for run in cases.runs(case_id)]
    run_ids = {run["run_id"] for run in runs}

    audit_entries = []
    withheld = 0
    for entry in audit_log.entries:
        if not _relates_to_case(entry.payload, case_id, run_ids):
            continue
        record = {
            "sequence": entry.sequence,
            "timestamp": entry.timestamp,
            "event_type": entry.event_type,
            "payload": _plain(entry.payload),
            "previous_hash": entry.previous_hash,
            "hash": entry.hash,
        }
        # A payload with personal data (e.g. a reason naming someone) is withheld, keeping its
        # hashes, because tokenizing it would break the entry's hash check.
        try:
            protector.assert_clean(record["payload"])
        except PrivacyViolation:
            record["payload"] = None
            record["payload_withheld"] = "Contains personal data; hashes kept for linking."
            withheld += 1
        audit_entries.append(record)

    transitions = [_plain(row) for row in cases.transitions(case_id)]
    versions = [_plain(version) for version in reviews.versions(case_id)]
    decisions = [_plain(decision) for decision in reviews.decisions(case_id)]
    exports = [_plain(export) for export in reviews.exports(case_id)]
    tool_calls = [_plain(event) for event in tool_events if _plain(event).get("run_id") in run_ids]

    timeline = sorted(
        [
            *({"at": r["started_at"], "event": "run.started", "ref": r["run_id"]} for r in runs),
            *(
                {"at": t["occurred_at"], "event": f"case.{t['action']}", "ref": t["actor_id"]}
                for t in transitions
            ),
            *(
                {"at": v["created_at"], "event": f"draft.v{v['version']}", "ref": v["author_id"]}
                for v in versions
            ),
            *(
                {"at": d["decided_at"], "event": f"review.{d['action']}", "ref": d["actor_id"]}
                for d in decisions
            ),
            *(
                {"at": x["exported_at"], "event": "sar.exported", "ref": x["exported_by"]}
                for x in exports
            ),
        ],
        key=lambda item: (item["at"], item["event"]),
    )

    body = {
        "package": "Case evidence package",
        "format_version": FORMAT_VERSION,
        "synthetic_data": True,
        "case": _plain(case),
        "evidence": _plain(evidence),
        "runs": runs,
        "case_transitions": transitions,
        "draft_versions": versions,
        "review_decisions": decisions,
        "sar_exports": exports,
        "governance": {
            "approved_agent_models": dict(agent_models),
            "prompt_and_skill_pins": dict(prompt_pins),
        },
        "tool_calls": tool_calls,
        "timeline": timeline,
        "exported_by": exported_by,
        "role": role,
        "exported_at": datetime.now(UTC).isoformat(),
    }
    audit_section = {
        "source_chain_verified": audit_log.verify(),
        "entries": audit_entries,
        "withheld_payloads": withheld,
    }

    # Tokenize everything except the audit entries, whose hashes must stay checkable.
    safe = protector.sanitize_payload(body)
    if not isinstance(safe, dict):
        raise TypeError("Sanitized evidence package must be a JSON object")
    safe["audit_events"] = audit_section
    try:
        protector.assert_clean(safe)
    except PrivacyViolation as error:
        raise EvidencePackageError("Evidence package still contains personal data") from error

    digest = hashlib.sha256(_canonical(safe)).hexdigest()
    package = {**safe, "package_sha256": digest}
    return EvidencePackage(
        case_id=case_id,
        sha256=digest,
        json_bytes=json.dumps(package, indent=2, sort_keys=True).encode("utf-8"),
    )


def verify_evidence_package(json_bytes: bytes) -> PackageVerification:
    """Check a package using only its bytes: the digest and each included audit entry."""
    package = json.loads(json_bytes)
    if not isinstance(package, dict) or "package_sha256" not in package:
        raise EvidencePackageError("Not an evidence package")
    claimed = package.pop("package_sha256")
    digest_ok = hashlib.sha256(_canonical(package)).hexdigest() == claimed

    checked = withheld = 0
    entries_ok = True
    for entry in package.get("audit_events", {}).get("entries", []):
        if entry.get("payload") is None:
            withheld += 1
            continue
        checked += 1
        expected = entry_digest(
            entry["sequence"],
            entry["timestamp"],
            entry["event_type"],
            entry["payload"],
            entry["previous_hash"],
        )
        entries_ok = entries_ok and expected == entry["hash"]
    return PackageVerification(
        digest_ok=digest_ok,
        audit_entries_checked=checked,
        audit_entries_withheld=withheld,
        audit_entries_ok=entries_ok,
    )
