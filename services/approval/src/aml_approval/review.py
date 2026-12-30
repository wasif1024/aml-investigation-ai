"""HIT-01 to HIT-04: the L1 owner reviews the draft, closes or proposes escalation, an
independent L2 decides the escalation (four-eyes), and the MLRO approves the SAR draft and
exports it. Nothing is ever filed: there is no outbound filing endpoint.

Every decision needs a reason. Every edit is a new draft version that must pass the same
citation, number, schema and privacy checks as the agent's draft, because both go through
the same ``DraftRenderer`` (SRS review 7).
"""

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import uuid4

from aml_case import CaseRecord, CaseState

from .pdf import render_text_pdf

DraftSource = Literal["agent", "l1_edit"]


class ReviewAction(StrEnum):
    ACCEPT = "accept"
    EDIT = "edit"
    REJECT = "reject"


class ReviewError(ValueError):
    """A review decision was refused."""


class DraftRenderer(Protocol):
    """Validates and renders a typed draft; raises if any citation or value check fails."""

    def render_draft(
        self, *, case_id: str, run_id: str, draft: Mapping[str, Any]
    ) -> dict[str, Any]: ...


class CaseLookup(Protocol):
    def get(self, case_id: str) -> CaseRecord | None: ...

    def close_false_positive(
        self, *, case_id: str, actor_id: str, role: str, reason: str, draft_version: int
    ) -> CaseRecord: ...

    def propose_escalation(
        self, *, case_id: str, actor_id: str, role: str, reason: str, draft_version: int
    ) -> CaseRecord: ...

    def approve_escalation(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: str,
        reason: str,
        other_investigators: frozenset[str],
    ) -> CaseRecord: ...

    def reject_escalation(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: str,
        reason: str,
        other_investigators: frozenset[str],
    ) -> CaseRecord: ...

    def approve_sar(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: str,
        reason: str,
        other_investigators: frozenset[str],
    ) -> CaseRecord: ...

    def reject_sar(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: str,
        reason: str,
        other_investigators: frozenset[str],
    ) -> CaseRecord: ...

    def transitions(self, case_id: str) -> tuple[dict[str, Any], ...]: ...


class DecisionAuditSink(Protocol):
    """Matches ``HashChainedAuditLog.append`` (AUD-01 records every human decision)."""

    def append(self, event_type: str, payload: dict[str, Any]) -> Any: ...


@dataclass(frozen=True)
class DraftVersion:
    case_id: str
    version: int
    run_id: str
    source: DraftSource
    author_id: str
    created_at: str
    draft: Mapping[str, Any]


@dataclass(frozen=True)
class SarDraftExport:
    """An approved SAR draft as JSON and PDF bytes. It is exported, never filed."""

    case_id: str
    draft_version: int
    exported_by: str
    exported_at: str
    json_bytes: bytes
    pdf_bytes: bytes


NOT_FILED = "SAR DRAFT - FOR INTERNAL REVIEW ONLY. NOT FILED WITH ANY REGULATOR."


@dataclass(frozen=True)
class ReviewDecision:
    decision_id: str
    case_id: str
    actor_id: str
    role: str
    action: ReviewAction
    reason: str
    draft_version: int
    recommendation_changed: bool
    decided_at: str


def _json(value: Mapping[str, Any]) -> str:
    return json.dumps(dict(value), sort_keys=True, separators=(",", ":"), allow_nan=False)


class SQLiteDraftReviewStore:
    def __init__(
        self,
        database_path: str | Path,
        cases: CaseLookup,
        renderer: DraftRenderer,
        audit: DecisionAuditSink | None = None,
    ):
        self._database_path = str(database_path)
        if not self._database_path or self._database_path == ":memory:":
            raise ValueError("SQLiteDraftReviewStore requires a persistent, file-backed database")
        self._cases = cases
        self._renderer = renderer
        self._audit = audit
        with sqlite3.connect(self._database_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS draft_versions (
                    case_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    run_id TEXT NOT NULL,
                    source TEXT NOT NULL CHECK (source IN ('agent', 'l1_edit')),
                    author_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    draft_json TEXT NOT NULL,
                    PRIMARY KEY (case_id, version)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS review_decisions (
                    decision_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    action TEXT NOT NULL CHECK (action IN ('accept', 'edit', 'reject')),
                    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
                    draft_version INTEGER NOT NULL,
                    recommendation_changed INTEGER NOT NULL,
                    decided_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS sar_exports (
                    export_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    draft_version INTEGER NOT NULL,
                    exported_by TEXT NOT NULL,
                    exported_at TEXT NOT NULL,
                    json_sha256 TEXT NOT NULL,
                    pdf_sha256 TEXT NOT NULL
                )
                """
            )
            # Versions, decisions and exports are history: the database refuses changes.
            for table in ("draft_versions", "review_decisions", "sar_exports"):
                for operation in ("UPDATE", "DELETE"):
                    connection.execute(
                        f"""
                        CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()}
                        BEFORE {operation} ON {table}
                        BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END
                        """
                    )

    def import_agent_draft(
        self, *, case_id: str, run_id: str, draft: Mapping[str, Any]
    ) -> DraftVersion:
        """Record the agent's submitted, already-validated draft as version 1."""
        created_at = datetime.now(UTC).isoformat()
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._latest_row(connection, case_id) is not None:
                raise ReviewError(f"Case {case_id} already has a draft under review")
            connection.execute(
                """
                INSERT INTO draft_versions
                    (case_id, version, run_id, source, author_id, created_at, draft_json)
                VALUES (?, 1, ?, 'agent', 'agent_runtime', ?, ?)
                """,
                (case_id, run_id, created_at, _json(draft)),
            )
            connection.commit()
        return self.latest_version(case_id)

    def accept(self, *, case_id: str, actor_id: str, role: str, reason: str) -> ReviewDecision:
        return self._decide(case_id, actor_id, role, reason, ReviewAction.ACCEPT, None)

    def reject(self, *, case_id: str, actor_id: str, role: str, reason: str) -> ReviewDecision:
        return self._decide(case_id, actor_id, role, reason, ReviewAction.REJECT, None)

    def edit(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: str,
        reason: str,
        draft: Mapping[str, Any],
    ) -> ReviewDecision:
        """Save an edited typed draft as a new version, after the agent draft's checks."""
        return self._decide(case_id, actor_id, role, reason, ReviewAction.EDIT, draft)

    def close_false_positive(
        self, *, case_id: str, actor_id: str, role: str, reason: str
    ) -> CaseRecord:
        """HIT-02: the L1 owner closes the case alone, on the accepted draft.

        The accepted version must recommend ``close``. To close against a different
        recommendation, the owner first edits it, with a reason (HIT-01), and accepts the edit.
        """
        version = self._owner_basis(case_id, actor_id, role, reason, "close")
        closed = self._cases.close_false_positive(
            case_id=case_id,
            actor_id=actor_id,
            role=role,
            reason=reason.strip(),
            draft_version=version,
        )
        self._audit_case_event(
            "case.closed_false_positive", "HIT-02", case_id, actor_id, role, reason, version
        )
        return closed

    def propose_escalation(
        self, *, case_id: str, actor_id: str, role: str, reason: str
    ) -> CaseRecord:
        """HIT-03: the L1 owner proposes escalation on an accepted ``escalate`` draft."""
        version = self._owner_basis(case_id, actor_id, role, reason, "escalate")
        proposed = self._cases.propose_escalation(
            case_id=case_id,
            actor_id=actor_id,
            role=role,
            reason=reason.strip(),
            draft_version=version,
        )
        self._audit_case_event(
            "escalation.proposed", "HIT-03", case_id, actor_id, role, reason, version
        )
        return proposed

    def approve_escalation(
        self, *, case_id: str, actor_id: str, role: str, reason: str
    ) -> CaseRecord:
        """HIT-03 four-eyes: an L2 who neither investigated nor reviewed the case approves."""
        approved = self._cases.approve_escalation(
            case_id=case_id,
            actor_id=actor_id,
            role=role,
            reason=reason,
            other_investigators=self.reviewers(case_id),
        )
        self._audit_case_event(
            "escalation.approved_l2", "HIT-03", case_id, actor_id, role, reason, None
        )
        return approved

    def reject_escalation(
        self, *, case_id: str, actor_id: str, role: str, reason: str
    ) -> CaseRecord:
        """HIT-03: an independent L2 rejects the escalation with a reason."""
        rejected = self._cases.reject_escalation(
            case_id=case_id,
            actor_id=actor_id,
            role=role,
            reason=reason,
            other_investigators=self.reviewers(case_id),
        )
        self._audit_case_event(
            "escalation.rejected_l2", "HIT-03", case_id, actor_id, role, reason, None
        )
        return rejected

    def approve_sar(self, *, case_id: str, actor_id: str, role: str, reason: str) -> CaseRecord:
        """HIT-04: after the L2, an MLRO independent of the case approves the SAR draft."""
        approved = self._cases.approve_sar(
            case_id=case_id,
            actor_id=actor_id,
            role=role,
            reason=reason,
            other_investigators=self.reviewers(case_id),
        )
        self._audit_case_event("sar.approved_mlro", "HIT-04", case_id, actor_id, role, reason, None)
        return approved

    def reject_sar(self, *, case_id: str, actor_id: str, role: str, reason: str) -> CaseRecord:
        """HIT-04: the MLRO rejects the SAR draft with a reason; the case returns to review."""
        rejected = self._cases.reject_sar(
            case_id=case_id,
            actor_id=actor_id,
            role=role,
            reason=reason,
            other_investigators=self.reviewers(case_id),
        )
        self._audit_case_event("sar.rejected_mlro", "HIT-04", case_id, actor_id, role, reason, None)
        return rejected

    def export_sar_draft(self, *, case_id: str, actor_id: str, role: str) -> SarDraftExport:
        """HIT-04: export the approved SAR draft as JSON and PDF bytes. Nothing is filed.

        Works only for the MLRO, on a case closed as escalated whose latest proposal has an
        L2 approval and then an MLRO approval by two different people. The bytes are
        returned to the caller; this service has no outbound filing endpoint.
        """
        if role != "mlro":
            raise ReviewError("Only the MLRO may export a SAR draft")
        case = self._cases.get(case_id)
        if case is None:
            raise ReviewError(f"Unknown case: {case_id}")
        if case.state != CaseState.CLOSED_ESCALATED:
            raise ReviewError("A SAR draft can be exported only after both L2 and MLRO approval")
        proposal, l2, mlro = self._approved_escalation(case_id)
        version_number = proposal["draft_version"]
        version = next(
            (item for item in self.versions(case_id) if item.version == version_number), None
        )
        if version is None:
            raise ReviewError(f"Approved draft version {version_number} is missing")

        exported_at = datetime.now(UTC).isoformat()
        payload = {
            "document": "SAR draft",
            "status": NOT_FILED,
            "synthetic_data": True,
            "case_id": case_id,
            "draft_version": version_number,
            "draft": dict(version.draft),
            "proposal": _step(proposal),
            "approvals": {"l2": _step(l2), "mlro": _step(mlro)},
            "exported_by": actor_id,
            "exported_at": exported_at,
        }
        json_bytes = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
        pdf_bytes = render_text_pdf(_pdf_lines(payload))
        export = SarDraftExport(
            case_id=case_id,
            draft_version=version_number,
            exported_by=actor_id,
            exported_at=exported_at,
            json_bytes=json_bytes,
            pdf_bytes=pdf_bytes,
        )
        hashes = (hashlib.sha256(json_bytes).hexdigest(), hashlib.sha256(pdf_bytes).hexdigest())
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO sar_exports
                    (export_id, case_id, draft_version, exported_by, exported_at,
                     json_sha256, pdf_sha256)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (str(uuid4()), case_id, version_number, actor_id, exported_at, *hashes),
            )
            if self._audit is not None:
                self._audit.append(
                    "sar.exported",
                    {
                        "control": "HIT-04",
                        "case_id": case_id,
                        "actor_id": actor_id,
                        "role": role,
                        "draft_version": version_number,
                        "json_sha256": hashes[0],
                        "pdf_sha256": hashes[1],
                        "filed": False,
                    },
                )
            connection.commit()
        return export

    def exports(self, case_id: str) -> tuple[dict[str, Any], ...]:
        """Every SAR draft export of the case, with its file hashes, oldest first."""
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                """
                SELECT export_id, draft_version, exported_by, exported_at, json_sha256,
                       pdf_sha256
                FROM sar_exports WHERE case_id = ? ORDER BY rowid
                """,
                (case_id,),
            ).fetchall()
        keys = (
            "export_id",
            "draft_version",
            "exported_by",
            "exported_at",
            "json_sha256",
            "pdf_sha256",
        )
        return tuple(dict(zip(keys, row, strict=True)) for row in rows)

    def _approved_escalation(
        self, case_id: str
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        history = self._cases.transitions(case_id)
        proposals = [
            index for index, row in enumerate(history) if row["action"] == "propose_escalation"
        ]
        if not proposals:
            raise ReviewError("The case has no escalation proposal")
        after = history[proposals[-1] :]
        l2 = next((row for row in after if row["action"] == "approve_l2"), None)
        mlro = next((row for row in after if row["action"] == "approve_mlro"), None)
        if l2 is None or mlro is None or l2["actor_id"] == mlro["actor_id"]:
            raise ReviewError("A SAR draft needs an L2 and an MLRO approval by different people")
        return after[0], l2, mlro

    def reviewers(self, case_id: str) -> frozenset[str]:
        """People who reviewed or wrote any version of the case's draft."""
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                """
                SELECT actor_id FROM review_decisions WHERE case_id = ?
                UNION SELECT author_id FROM draft_versions
                WHERE case_id = ? AND source = 'l1_edit'
                """,
                (case_id, case_id),
            ).fetchall()
        return frozenset(row[0] for row in rows)

    def _owner_basis(
        self, case_id: str, actor_id: str, role: str, reason: str, recommendation: str
    ) -> int:
        """The accepted latest version the owner's decision rests on; it must match."""
        if not reason.strip():
            raise ReviewError("A reason is required for this decision")
        self._assert_owner_may_review(case_id, actor_id, role)
        with sqlite3.connect(self._database_path) as connection:
            latest = self._latest_row(connection, case_id)
            if latest is None:
                raise ReviewError(f"Case {case_id} has no draft under review")
            version = latest[0]
            if self._version_outcome(connection, case_id, version) != ReviewAction.ACCEPT:
                raise ReviewError("Accept a draft version before deciding the case")
        accepted = json.loads(latest[5]).get("recommendation")
        if accepted != recommendation:
            raise ReviewError(
                f"The accepted draft recommends {accepted!r}; edit it to recommend "
                f"{recommendation!r}, with a reason, before this decision"
            )
        return version

    def _audit_case_event(
        self,
        event_type: str,
        control: str,
        case_id: str,
        actor_id: str,
        role: str,
        reason: str,
        draft_version: int | None,
    ) -> None:
        if self._audit is None:
            return
        self._audit.append(
            event_type,
            {
                "control": control,
                "case_id": case_id,
                "actor_id": actor_id,
                "role": role,
                "reason": reason.strip(),
                "draft_version": draft_version,
            },
        )

    def latest_version(self, case_id: str) -> DraftVersion:
        with sqlite3.connect(self._database_path) as connection:
            row = self._latest_row(connection, case_id)
        if row is None:
            raise ReviewError(f"Case {case_id} has no draft under review")
        return self._version(case_id, row)

    def versions(self, case_id: str) -> tuple[DraftVersion, ...]:
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                """
                SELECT version, run_id, source, author_id, created_at, draft_json
                FROM draft_versions WHERE case_id = ? ORDER BY version
                """,
                (case_id,),
            ).fetchall()
        return tuple(self._version(case_id, row) for row in rows)

    def decisions(self, case_id: str) -> tuple[ReviewDecision, ...]:
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                """
                SELECT decision_id, actor_id, role, action, reason, draft_version,
                       recommendation_changed, decided_at
                FROM review_decisions WHERE case_id = ? ORDER BY rowid
                """,
                (case_id,),
            ).fetchall()
        return tuple(
            ReviewDecision(
                decision_id=row[0],
                case_id=case_id,
                actor_id=row[1],
                role=row[2],
                action=ReviewAction(row[3]),
                reason=row[4],
                draft_version=row[5],
                recommendation_changed=bool(row[6]),
                decided_at=row[7],
            )
            for row in rows
        )

    def _decide(
        self,
        case_id: str,
        actor_id: str,
        role: str,
        reason: str,
        action: ReviewAction,
        edited_draft: Mapping[str, Any] | None,
    ) -> ReviewDecision:
        if not reason.strip():
            raise ReviewError("A reason is required for every review decision")
        self._assert_owner_may_review(case_id, actor_id, role)
        decided_at = datetime.now(UTC).isoformat()

        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            latest = self._latest_row(connection, case_id)
            if latest is None:
                raise ReviewError(f"Case {case_id} has no draft under review")
            latest_version, run_id = latest[0], latest[1]
            latest_draft = json.loads(latest[5])
            outcome = self._version_outcome(connection, case_id, latest_version)
            if outcome == ReviewAction.ACCEPT:
                raise ReviewError("The accepted draft is final; no further review decisions")
            if action != ReviewAction.EDIT and outcome is not None:
                raise ReviewError(f"Draft version {latest_version} was already {outcome}ed")

            version = latest_version
            recommendation_changed = False
            if action == ReviewAction.EDIT:
                # The same validation as the agent's submission, never a weaker human path.
                rendered = self._renderer.render_draft(
                    case_id=case_id, run_id=run_id, draft=edited_draft or {}
                )
                version = latest_version + 1
                recommendation_changed = rendered.get("recommendation") != latest_draft.get(
                    "recommendation"
                )
                connection.execute(
                    """
                    INSERT INTO draft_versions
                        (case_id, version, run_id, source, author_id, created_at, draft_json)
                    VALUES (?, ?, ?, 'l1_edit', ?, ?, ?)
                    """,
                    (case_id, version, run_id, actor_id, decided_at, _json(rendered)),
                )
            elif action == ReviewAction.REJECT:
                recommendation_changed = True

            decision = ReviewDecision(
                decision_id=str(uuid4()),
                case_id=case_id,
                actor_id=actor_id,
                role=role,
                action=action,
                reason=reason.strip(),
                draft_version=version,
                recommendation_changed=recommendation_changed,
                decided_at=decided_at,
            )
            connection.execute(
                """
                INSERT INTO review_decisions
                    (decision_id, case_id, actor_id, role, action, reason, draft_version,
                     recommendation_changed, decided_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision.decision_id,
                    case_id,
                    actor_id,
                    role,
                    action,
                    decision.reason,
                    version,
                    int(recommendation_changed),
                    decided_at,
                ),
            )
            # Logged before commit: a decision is never stored without its audit event.
            if self._audit is not None:
                self._audit.append(
                    "draft.decision",
                    {
                        "control": "HIT-01",
                        "decision_id": decision.decision_id,
                        "case_id": case_id,
                        "actor_id": actor_id,
                        "role": role,
                        "action": str(action),
                        "draft_version": version,
                        "recommendation_changed": recommendation_changed,
                        "reason": decision.reason,
                    },
                )
            connection.commit()
        return decision

    def _assert_owner_may_review(self, case_id: str, actor_id: str, role: str) -> None:
        case = self._cases.get(case_id)
        if case is None:
            raise ReviewError(f"Unknown case: {case_id}")
        if role != "l1_investigator" or case.assigned_role != "l1_investigator":
            raise ReviewError("Only the case's assigned L1 investigator may review its draft")
        if case.assigned_to != actor_id:
            raise ReviewError("Only the case's assigned L1 investigator may review its draft")
        if case.state != CaseState.PENDING_REVIEW:
            raise ReviewError(f"Case {case_id} must be Pending review to review its draft")

    @staticmethod
    def _latest_row(connection: sqlite3.Connection, case_id: str) -> tuple | None:
        return connection.execute(
            """
            SELECT version, run_id, source, author_id, created_at, draft_json
            FROM draft_versions WHERE case_id = ? ORDER BY version DESC LIMIT 1
            """,
            (case_id,),
        ).fetchone()

    @staticmethod
    def _version_outcome(
        connection: sqlite3.Connection, case_id: str, version: int
    ) -> ReviewAction | None:
        row = connection.execute(
            """
            SELECT action FROM review_decisions
            WHERE case_id = ? AND draft_version = ? AND action IN ('accept', 'reject')
            ORDER BY rowid DESC LIMIT 1
            """,
            (case_id, version),
        ).fetchone()
        return ReviewAction(row[0]) if row else None

    @staticmethod
    def _version(case_id: str, row: tuple) -> DraftVersion:
        draft = json.loads(row[5])
        if not isinstance(draft, dict):
            raise TypeError("Stored draft version must be a JSON object")
        return DraftVersion(
            case_id=case_id,
            version=row[0],
            run_id=row[1],
            source=row[2],
            author_id=row[3],
            created_at=row[4],
            draft=draft,
        )


def _step(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "actor_id": row["actor_id"],
        "role": row["role"],
        "reason": row["reason"],
        "at": row["occurred_at"],
    }


def _pdf_lines(payload: Mapping[str, Any]) -> list[str]:
    draft = payload["draft"]
    lines = [
        NOT_FILED,
        "Synthetic data. Generated for a fictional bank.",
        "",
        f"Case: {payload['case_id']}    Draft version: {payload['draft_version']}",
        f"Exported by {payload['exported_by']} at {payload['exported_at']}",
        "",
        "SUMMARY",
        *str(draft.get("summary", "")).splitlines(),
        "",
        "CITED CLAIMS",
    ]
    for claim in draft.get("claims", []):
        cited = ", ".join(claim.get("evidence_ids", []))
        lines.append(f"- {claim.get('statement', '')} [evidence: {cited}]")
    lines += ["", "CONCLUSION", *str(draft.get("conclusion", "")).splitlines(), "", "APPROVALS"]
    for label, step in (
        ("Proposed by L1", payload["proposal"]),
        ("Approved by L2", payload["approvals"]["l2"]),
        ("Approved by MLRO", payload["approvals"]["mlro"]),
    ):
        lines.append(f"{label}: {step['actor_id']} at {step['at']}")
        lines.append(f"  Reason: {step['reason']}")
    lines += ["", NOT_FILED]
    return lines
