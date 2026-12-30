"""HIT-01 to HIT-03: the L1 owner reviews the draft, closes or proposes escalation, and an
independent L2 decides the escalation (four-eyes).

Every decision needs a reason. Every edit is a new draft version that must pass the same
citation, number, schema and privacy checks as the agent's draft, because both go through
the same ``DraftRenderer`` (SRS review 7).
"""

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
            # Versions and decisions are history: the database refuses changes to them.
            for table in ("draft_versions", "review_decisions"):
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
