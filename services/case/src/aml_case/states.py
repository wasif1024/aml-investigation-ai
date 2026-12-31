import json
import sqlite3
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol


class CaseState(StrEnum):
    NEW = "New"
    ASSIGNED = "Assigned"
    IN_REVIEW = "In review"
    PENDING_REVIEW = "Pending review"
    INFO_REQUESTED = "Info requested"
    L2_REVIEW = "L2 review"
    MLRO_REVIEW = "MLRO review"
    CLOSED_FALSE_POSITIVE = "Closed false positive"
    CLOSED_NO_ESCALATION = "Closed no escalation"
    CLOSED_ESCALATED = "Closed escalated"


class CaseAction(StrEnum):
    ASSIGN = "assign"
    REASSIGN = "reassign"
    START_RUN = "start_run"
    SUBMIT_DRAFT = "submit_draft"
    REQUEST_INFORMATION = "request_information"
    PROPOSE_ESCALATION = "propose_escalation"
    RETURN_TO_REVIEW = "return_to_review"
    APPROVE_L2 = "approve_l2"
    REJECT_L2 = "reject_l2"
    APPROVE_MLRO = "approve_mlro"
    REJECT_MLRO = "reject_mlro"
    CLOSE_FALSE_POSITIVE = "close_false_positive"
    CLOSE_NO_ESCALATION = "close_no_escalation"
    STOP_RUN = "stop_run"
    RUN_REFUSED = "run_refused"


CaseRole = Literal["l1_investigator", "l2_senior_investigator", "mlro"]

TERMINAL_STATES = frozenset(
    {
        CaseState.CLOSED_FALSE_POSITIVE,
        CaseState.CLOSED_NO_ESCALATION,
        CaseState.CLOSED_ESCALATED,
    }
)

_TRANSITIONS: dict[
    CaseAction,
    tuple[CaseState, frozenset[CaseRole], CaseState],
] = {
    CaseAction.ASSIGN: (
        CaseState.NEW,
        frozenset({"l1_investigator", "l2_senior_investigator"}),
        CaseState.ASSIGNED,
    ),
    CaseAction.START_RUN: (CaseState.ASSIGNED, frozenset({"l1_investigator"}), CaseState.IN_REVIEW),
    CaseAction.SUBMIT_DRAFT: (
        CaseState.IN_REVIEW,
        frozenset({"l1_investigator"}),
        CaseState.PENDING_REVIEW,
    ),
    CaseAction.REQUEST_INFORMATION: (
        CaseState.PENDING_REVIEW,
        frozenset({"l1_investigator", "l2_senior_investigator"}),
        CaseState.INFO_REQUESTED,
    ),
    CaseAction.PROPOSE_ESCALATION: (
        CaseState.PENDING_REVIEW,
        frozenset({"l1_investigator"}),
        CaseState.L2_REVIEW,
    ),
    CaseAction.RETURN_TO_REVIEW: (
        CaseState.INFO_REQUESTED,
        frozenset({"l1_investigator"}),
        CaseState.IN_REVIEW,
    ),
    CaseAction.APPROVE_L2: (
        CaseState.L2_REVIEW,
        frozenset({"l2_senior_investigator"}),
        CaseState.MLRO_REVIEW,
    ),
    CaseAction.REJECT_L2: (
        CaseState.L2_REVIEW,
        frozenset({"l2_senior_investigator"}),
        CaseState.PENDING_REVIEW,
    ),
    CaseAction.APPROVE_MLRO: (
        CaseState.MLRO_REVIEW,
        frozenset({"mlro"}),
        CaseState.CLOSED_ESCALATED,
    ),
    CaseAction.REJECT_MLRO: (
        CaseState.MLRO_REVIEW,
        frozenset({"mlro"}),
        CaseState.PENDING_REVIEW,
    ),
    CaseAction.CLOSE_FALSE_POSITIVE: (
        CaseState.PENDING_REVIEW,
        frozenset({"l1_investigator"}),
        CaseState.CLOSED_FALSE_POSITIVE,
    ),
    CaseAction.CLOSE_NO_ESCALATION: (
        CaseState.PENDING_REVIEW,
        frozenset({"l1_investigator", "l2_senior_investigator"}),
        CaseState.CLOSED_NO_ESCALATION,
    ),
}


# Actions with their own method, because each needs more than a role check.
_DEDICATED_ACTIONS: dict[CaseAction, str] = {
    CaseAction.CLOSE_FALSE_POSITIVE: "close_false_positive",
    CaseAction.PROPOSE_ESCALATION: "propose_escalation",
    CaseAction.APPROVE_L2: "approve_escalation",
    CaseAction.REJECT_L2: "reject_escalation",
    CaseAction.APPROVE_MLRO: "approve_sar",
    CaseAction.REJECT_MLRO: "reject_sar",
}

# Doing any of these makes someone an investigator of the case (HIT-03 four-eyes).
_INVESTIGATION_ACTIONS = (
    CaseAction.START_RUN,
    CaseAction.SUBMIT_DRAFT,
    CaseAction.REQUEST_INFORMATION,
    CaseAction.RETURN_TO_REVIEW,
    CaseAction.PROPOSE_ESCALATION,
    CaseAction.CLOSE_FALSE_POSITIVE,
    CaseAction.CLOSE_NO_ESCALATION,
)


class CaseTransitionError(ValueError):
    pass


@dataclass(frozen=True)
class CaseClosure:
    """HIT-02: who closed the case, when, why, and on which draft version."""

    case_id: str
    actor_id: str
    role: str
    reason: str
    draft_version: int
    closed_at: str


@dataclass(frozen=True)
class CaseRecord:
    case_id: str
    customer_id: str
    state: CaseState
    alert_ids: tuple[str, ...]
    manual_work: bool = False
    assigned_role: CaseRole | None = None
    assigned_to: str | None = None
    typologies: tuple[str, ...] = ()
    opened_at: str | None = None


@dataclass(frozen=True)
class QueueResult:
    """UI-01: the cases that match the filters, and counts over exactly those cases."""

    cases: tuple[CaseRecord, ...]
    total: int
    by_state: Mapping[str, int]
    by_typology: Mapping[str, int]
    by_owner: Mapping[str, int]


_CASE_COLUMNS = (
    "case_id, customer_id, state, alert_ids_json, manual_work, assigned_role, assigned_to, "
    "typologies_json, opened_at"
)


def case_age_days(record: CaseRecord, now: datetime) -> int | None:
    """Whole days since the case opened (CASE-03 age timer, UI-01 age filter)."""
    if record.opened_at is None:
        return None
    # Synthetic timestamps carry no zone; treat any naive time as UTC.
    opened = datetime.fromisoformat(record.opened_at)
    if opened.tzinfo is None:
        opened = opened.replace(tzinfo=UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return max((now - opened).days, 0)


def _case_record(row: tuple) -> CaseRecord:
    return CaseRecord(
        case_id=row[0],
        customer_id=row[1],
        state=CaseState(row[2]),
        alert_ids=tuple(json.loads(row[3])),
        manual_work=bool(row[4]),
        assigned_role=row[5],
        assigned_to=row[6],
        typologies=tuple(json.loads(row[7] or "[]")),
        opened_at=row[8],
    )


class RunStatus(StrEnum):
    RUNNING = "Running"
    STOPPED = "Stopped"
    PENDING_REVIEW = "Pending review"


@dataclass(frozen=True)
class InvestigationRun:
    run_id: str
    case_id: str
    owner_id: str
    status: RunStatus
    started_at: str
    stopped_at: str | None = None
    stop_reason: str | None = None
    partial_work: Mapping[str, Any] | None = None


class AgentSwitch(Protocol):
    """GOV-03 kill switch, as ``aml_governance.SQLiteKillSwitch`` provides it."""

    def is_enabled(self) -> bool: ...


class SQLiteCaseStore:
    def __init__(self, database_path: str | Path, kill_switch: AgentSwitch | None = None):
        self._database_path = str(database_path)
        self._kill_switch = kill_switch
        if not self._database_path or self._database_path == ":memory:":
            raise ValueError("SQLiteCaseStore requires a persistent, file-backed database")
        with sqlite3.connect(self._database_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS cases (
                    case_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    alert_ids_json TEXT NOT NULL,
                    manual_work INTEGER NOT NULL DEFAULT 0,
                    assigned_role TEXT,
                    assigned_to TEXT
                )
                """
            )
            for column in ("typologies_json TEXT", "opened_at TEXT"):
                try:
                    connection.execute(f"ALTER TABLE cases ADD COLUMN {column}")
                except sqlite3.OperationalError:
                    pass
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS case_transitions (
                    transition_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id TEXT NOT NULL,
                    from_state TEXT NOT NULL,
                    to_state TEXT NOT NULL,
                    action TEXT NOT NULL,
                    role TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    reason TEXT,
                    assigned_to TEXT
                )
                """
            )
            for column in ("assigned_to TEXT", "draft_version INTEGER"):
                try:
                    connection.execute(f"ALTER TABLE case_transitions ADD COLUMN {column}")
                except sqlite3.OperationalError:
                    pass
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS investigation_runs (
                    run_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL
                )
                """
            )
            for column in ("stopped_at", "stop_reason", "partial_work_json"):
                try:
                    connection.execute(f"ALTER TABLE investigation_runs ADD COLUMN {column} TEXT")
                except sqlite3.OperationalError:
                    pass

    def create(
        self,
        *,
        case_id: str,
        customer_id: str,
        alert_ids: tuple[str, ...],
        typologies: tuple[str, ...] = (),
        opened_at: str | None = None,
    ) -> CaseRecord:
        record = CaseRecord(
            case_id=case_id,
            customer_id=customer_id,
            state=CaseState.NEW,
            alert_ids=tuple(alert_ids),
            typologies=tuple(sorted(set(typologies))),
            opened_at=opened_at or datetime.now(UTC).isoformat(),
        )
        with sqlite3.connect(self._database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO cases
                    (case_id, customer_id, state, alert_ids_json, manual_work,
                     typologies_json, opened_at)
                VALUES (?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    record.case_id,
                    record.customer_id,
                    record.state,
                    json.dumps(list(record.alert_ids), separators=(",", ":")),
                    json.dumps(list(record.typologies), separators=(",", ":")),
                    record.opened_at,
                ),
            )
        return record

    def get(self, case_id: str) -> CaseRecord | None:
        with sqlite3.connect(self._database_path) as connection:
            row = connection.execute(
                f"SELECT {_CASE_COLUMNS} FROM cases WHERE case_id = ?", (case_id,)
            ).fetchone()
        return _case_record(row) if row else None

    def list_assigned(self, assigned_to: str) -> tuple[CaseRecord, ...]:
        if not assigned_to.strip():
            raise CaseTransitionError("An assignee ID is required")
        terminal = tuple(state.value for state in TERMINAL_STATES)
        placeholders = ",".join("?" for _ in terminal)
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                f"""
                SELECT {_CASE_COLUMNS} FROM cases
                WHERE assigned_to = ? AND state NOT IN ({placeholders})
                ORDER BY case_id
                """,
                (assigned_to, *terminal),
            ).fetchall()
        return tuple(_case_record(row) for row in rows)

    def list_unassigned(self) -> tuple[CaseRecord, ...]:
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                f"SELECT {_CASE_COLUMNS} FROM cases WHERE assigned_to IS NULL ORDER BY case_id"
            ).fetchall()
        return tuple(_case_record(row) for row in rows)

    def queue(
        self,
        *,
        state: CaseState | None = None,
        owner: str | None = None,
        unassigned: bool = False,
        typology: str | None = None,
        min_age_days: int | None = None,
        max_age_days: int | None = None,
        now: datetime | None = None,
    ) -> QueueResult:
        """UI-01: filter cases by state, owner, typology and age; count the matches."""
        if owner is not None and unassigned:
            raise CaseTransitionError("Filter by an owner or by unassigned, not both")
        for name, value in (("min_age_days", min_age_days), ("max_age_days", max_age_days)):
            if value is not None and (isinstance(value, bool) or value < 0):
                raise CaseTransitionError(f"{name} must be a non-negative number of days")
        reference = now or datetime.now(UTC)
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                f"SELECT {_CASE_COLUMNS} FROM cases ORDER BY opened_at, case_id"
            ).fetchall()
        matched = []
        for record in map(_case_record, rows):
            age = case_age_days(record, reference)
            if state is not None and record.state != CaseState(state):
                continue
            if owner is not None and record.assigned_to != owner:
                continue
            if unassigned and record.assigned_to is not None:
                continue
            if typology is not None and typology not in record.typologies:
                continue
            if min_age_days is not None and (age is None or age < min_age_days):
                continue
            if max_age_days is not None and (age is None or age > max_age_days):
                continue
            matched.append(record)
        by_typology: dict[str, int] = {}
        for record in matched:
            for item in record.typologies:
                by_typology[item] = by_typology.get(item, 0) + 1
        return QueueResult(
            cases=tuple(matched),
            total=len(matched),
            by_state=dict(Counter(str(record.state) for record in matched)),
            by_typology=dict(sorted(by_typology.items())),
            by_owner=dict(Counter(record.assigned_to or "unassigned" for record in matched)),
        )

    def assignment_history(self, case_id: str) -> tuple[dict[str, str | None], ...]:
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                """
                SELECT from_state, to_state, action, role, actor_id, occurred_at, reason, assigned_to
                FROM case_transitions
                WHERE case_id = ? AND action IN ('assign', 'reassign')
                ORDER BY transition_id
                """,
                (case_id,),
            ).fetchall()
        return tuple(
            {
                "from_state": row[0],
                "to_state": row[1],
                "action": row[2],
                "role": row[3],
                "actor_id": row[4],
                "occurred_at": row[5],
                "reason": row[6],
                "assigned_to": row[7],
            }
            for row in rows
        )

    def start_investigation_run(
        self,
        *,
        run_id: str,
        case_id: str,
        owner_id: str,
        reason: str | None = None,
    ) -> InvestigationRun:
        if not run_id.strip():
            raise CaseTransitionError("A non-empty run ID is required")
        if not owner_id.strip():
            raise CaseTransitionError("A non-empty owner ID is required")
        started_at = datetime.now(UTC).isoformat()
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            case_row = connection.execute(
                """
                SELECT state, assigned_role, assigned_to
                FROM cases WHERE case_id = ?
                """,
                (case_id,),
            ).fetchone()
            if case_row is None:
                raise CaseTransitionError(f"Unknown case: {case_id}")
            active = connection.execute(
                """
                SELECT run_id FROM investigation_runs
                WHERE case_id = ? AND status = 'Running'
                """,
                (case_id,),
            ).fetchone()
            if active is not None:
                raise CaseTransitionError(f"Case {case_id} already has an active investigation run")
            state = CaseState(case_row[0])
            if state != CaseState.ASSIGNED:
                raise CaseTransitionError(f"Case {case_id} must be Assigned before starting a run")
            if case_row[1] != "l1_investigator" or case_row[2] != owner_id:
                raise CaseTransitionError(
                    "Only the assigned L1 investigator may start this case's run"
                )
            if self._kill_switch is not None and not self._kill_switch.is_enabled():
                # GOV-03: record the refused run, then refuse it.
                connection.execute(
                    """
                    INSERT INTO case_transitions
                        (case_id, from_state, to_state, action, role, actor_id,
                         occurred_at, reason, assigned_to)
                    VALUES (?, ?, ?, 'run_refused', 'l1_investigator', ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        state,
                        state,
                        owner_id,
                        started_at,
                        "Agent investigations are switched off.",
                        owner_id,
                    ),
                )
                connection.commit()
                raise CaseTransitionError("Agent investigations are switched off (GOV-03)")
            duplicate = connection.execute(
                "SELECT run_id FROM investigation_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if duplicate is not None:
                raise CaseTransitionError(f"Run ID already exists: {run_id}")

            connection.execute(
                "UPDATE cases SET state = 'In review' WHERE case_id = ?",
                (case_id,),
            )
            connection.execute(
                """
                INSERT INTO investigation_runs
                    (run_id, case_id, owner_id, status, started_at)
                VALUES (?, ?, ?, 'Running', ?)
                """,
                (run_id, case_id, owner_id, started_at),
            )
            connection.execute(
                """
                INSERT INTO case_transitions
                    (case_id, from_state, to_state, action, role, actor_id,
                     occurred_at, reason, assigned_to)
                VALUES (?, 'Assigned', 'In review', 'start_run',
                        'l1_investigator', ?, ?, ?, ?)
                """,
                (case_id, owner_id, started_at, reason, owner_id),
            )
            connection.commit()
        return InvestigationRun(
            run_id=run_id,
            case_id=case_id,
            owner_id=owner_id,
            status=RunStatus.RUNNING,
            started_at=started_at,
        )

    def get_run(self, run_id: str) -> InvestigationRun | None:
        with sqlite3.connect(self._database_path) as connection:
            row = connection.execute(
                """
                SELECT case_id, owner_id, status, started_at,
                       stopped_at, stop_reason, partial_work_json
                FROM investigation_runs WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return InvestigationRun(
            run_id=run_id,
            case_id=row[0],
            owner_id=row[1],
            status=RunStatus(row[2]),
            started_at=row[3],
            stopped_at=row[4],
            stop_reason=row[5],
            partial_work=json.loads(row[6]) if row[6] else None,
        )

    def runs(self, case_id: str) -> tuple[InvestigationRun, ...]:
        """Every investigation run of the case, oldest first."""
        with sqlite3.connect(self._database_path) as connection:
            run_ids = [
                row[0]
                for row in connection.execute(
                    "SELECT run_id FROM investigation_runs WHERE case_id = ? "
                    "ORDER BY started_at, run_id",
                    (case_id,),
                )
            ]
        return tuple(run for run_id in run_ids if (run := self.get_run(run_id)) is not None)

    def stop_investigation_run(
        self,
        *,
        run_id: str,
        reason: str,
        partial_work: Mapping[str, Any],
    ) -> InvestigationRun:
        """AGT-06/NFR-11: stop a running run, keep the case state, save partial work, flag it.

        The caller must pass partial work that is already sanitized; it is stored as given.
        """
        if not reason.strip():
            raise CaseTransitionError("Stopped-run reason is required")
        partial_work_json = json.dumps(
            dict(partial_work), sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        stopped_at = datetime.now(UTC).isoformat()
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            run_row = connection.execute(
                "SELECT case_id, status FROM investigation_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if run_row is None:
                raise CaseTransitionError(f"Unknown run: {run_id}")
            case_id, status = run_row
            if RunStatus(status) != RunStatus.RUNNING:
                raise CaseTransitionError(f"Run {run_id} is not running and cannot be stopped")
            case_row = connection.execute(
                "SELECT state FROM cases WHERE case_id = ?", (case_id,)
            ).fetchone()
            if case_row is None:
                raise CaseTransitionError(f"Unknown case: {case_id}")
            current_state = CaseState(case_row[0])
            connection.execute(
                """
                UPDATE investigation_runs
                SET status = 'Stopped', stopped_at = ?, stop_reason = ?, partial_work_json = ?
                WHERE run_id = ?
                """,
                (stopped_at, reason, partial_work_json, run_id),
            )
            if current_state not in TERMINAL_STATES:
                connection.execute(
                    "UPDATE cases SET manual_work = 1 WHERE case_id = ?",
                    (case_id,),
                )
            connection.execute(
                """
                INSERT INTO case_transitions
                    (case_id, from_state, to_state, action, role, actor_id, occurred_at, reason, assigned_to)
                VALUES (?, ?, ?, ?, 'system', 'agent_runtime', ?, ?, NULL)
                """,
                (case_id, current_state, current_state, CaseAction.STOP_RUN, stopped_at, reason),
            )
            connection.commit()
        run = self.get_run(run_id)
        if run is None:
            raise CaseTransitionError(f"Unknown run: {run_id}")
        return run

    def transition(
        self,
        *,
        case_id: str,
        action: CaseAction,
        role: CaseRole,
        actor_id: str,
        reason: str | None = None,
        assigned_to: str | None = None,
    ) -> CaseRecord:
        if not actor_id.strip():
            raise CaseTransitionError("A non-empty actor ID is required")
        action = CaseAction(action)
        if action == CaseAction.REASSIGN:
            if role != "l2_senior_investigator":
                raise CaseTransitionError("Only L2 may reassign an open case")
            if not assigned_to:
                raise CaseTransitionError("Reassignment requires an assignee")
            with sqlite3.connect(self._database_path, timeout=30) as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT state FROM cases WHERE case_id = ?",
                    (case_id,),
                ).fetchone()
                if row is None:
                    raise CaseTransitionError(f"Unknown case: {case_id}")
                current_state = CaseState(row[0])
                if current_state in TERMINAL_STATES:
                    raise CaseTransitionError("A terminal case cannot be reassigned")
                occurred_at = datetime.now(UTC).isoformat()
                connection.execute(
                    """
                    UPDATE cases
                    SET assigned_role = 'l1_investigator', assigned_to = ?
                    WHERE case_id = ?
                    """,
                    (assigned_to, case_id),
                )
                connection.execute(
                    """
                    INSERT INTO case_transitions
                        (case_id, from_state, to_state, action, role, actor_id, occurred_at, reason, assigned_to)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        current_state,
                        current_state,
                        action,
                        role,
                        actor_id,
                        occurred_at,
                        reason,
                        assigned_to,
                    ),
                )
                connection.commit()
            return self.get(case_id)

        if action in _DEDICATED_ACTIONS:
            raise CaseTransitionError(
                f"Use {_DEDICATED_ACTIONS[action]}, which enforces who may perform {action}"
            )
        role_spec = _TRANSITIONS.get(action)
        if role_spec is None:
            raise CaseTransitionError(f"Unsupported case action: {action}")
        expected_state, allowed_roles, next_state = role_spec
        if role not in allowed_roles:
            raise CaseTransitionError(f"{role} cannot perform {action} in state {expected_state}")

        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT state, assigned_role, assigned_to
                FROM cases WHERE case_id = ?
                """,
                (case_id,),
            ).fetchone()
            if row is None:
                raise CaseTransitionError(f"Unknown case: {case_id}")
            current_state = CaseState(row[0])
            if current_state != expected_state:
                raise CaseTransitionError(
                    f"Cannot perform {action} in state {current_state}; requires {expected_state}"
                )

            if action == CaseAction.ASSIGN:
                if not assigned_to:
                    raise CaseTransitionError("Assignment requires an assignee")
                assigned_role = "l1_investigator"
            else:
                assigned_role = row[1]
                assigned_to = row[2]

            occurred_at = datetime.now(UTC).isoformat()
            connection.execute(
                """
                UPDATE cases
                SET state = ?, assigned_role = ?, assigned_to = ?
                WHERE case_id = ?
                """,
                (next_state, assigned_role, assigned_to, case_id),
            )
            connection.execute(
                """
                INSERT INTO case_transitions
                    (case_id, from_state, to_state, action, role, actor_id, occurred_at, reason, assigned_to)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    expected_state,
                    next_state,
                    action,
                    role,
                    actor_id,
                    occurred_at,
                    reason,
                    assigned_to,
                ),
            )
            connection.commit()
        return self.get(case_id)

    def close_false_positive(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: CaseRole,
        reason: str,
        draft_version: int,
    ) -> CaseRecord:
        """HIT-02: the case's L1 owner closes it alone, recording reason and draft version."""
        return self._owner_decision(
            CaseAction.CLOSE_FALSE_POSITIVE, case_id, actor_id, role, reason, draft_version
        )

    def propose_escalation(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: CaseRole,
        reason: str,
        draft_version: int,
    ) -> CaseRecord:
        """HIT-03: the case's L1 owner proposes escalation on a draft version."""
        return self._owner_decision(
            CaseAction.PROPOSE_ESCALATION, case_id, actor_id, role, reason, draft_version
        )

    def approve_escalation(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: CaseRole,
        reason: str,
        other_investigators: frozenset[str] = frozenset(),
    ) -> CaseRecord:
        """HIT-03 four-eyes: an L2 who did not investigate the case approves the escalation.

        ``other_investigators`` adds people the case store cannot see, such as draft
        reviewers recorded by the approval service.
        """
        return self._independent_decision(
            CaseAction.APPROVE_L2, case_id, actor_id, role, reason, other_investigators
        )

    def reject_escalation(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: CaseRole,
        reason: str,
        other_investigators: frozenset[str] = frozenset(),
    ) -> CaseRecord:
        """HIT-03: an independent L2 rejects the escalation, with a reason; back to review."""
        return self._independent_decision(
            CaseAction.REJECT_L2, case_id, actor_id, role, reason, other_investigators
        )

    def approve_sar(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: CaseRole,
        reason: str,
        other_investigators: frozenset[str] = frozenset(),
    ) -> CaseRecord:
        """HIT-04: the MLRO approves the SAR draft after the L2, closing the case escalated.

        The MLRO must be a different person from every investigator and from the L2 who
        approved this escalation, so two independent people sign it off.
        """
        return self._independent_decision(
            CaseAction.APPROVE_MLRO, case_id, actor_id, role, reason, other_investigators
        )

    def reject_sar(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: CaseRole,
        reason: str,
        other_investigators: frozenset[str] = frozenset(),
    ) -> CaseRecord:
        """HIT-04: the MLRO rejects the SAR draft with a reason; back to review."""
        return self._independent_decision(
            CaseAction.REJECT_MLRO, case_id, actor_id, role, reason, other_investigators
        )

    def transitions(self, case_id: str) -> tuple[dict[str, Any], ...]:
        """The case's full transition history, oldest first."""
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                """
                SELECT from_state, to_state, action, role, actor_id, occurred_at, reason,
                       assigned_to, draft_version
                FROM case_transitions WHERE case_id = ? ORDER BY transition_id
                """,
                (case_id,),
            ).fetchall()
        keys = (
            "from_state",
            "to_state",
            "action",
            "role",
            "actor_id",
            "occurred_at",
            "reason",
            "assigned_to",
            "draft_version",
        )
        return tuple(dict(zip(keys, row, strict=True)) for row in rows)

    def investigators(self, case_id: str) -> frozenset[str]:
        """Everyone who worked the case: assignees, run owners and investigation actors."""
        with sqlite3.connect(self._database_path) as connection:
            return self._investigators(connection, case_id)

    @staticmethod
    def _investigators(connection: sqlite3.Connection, case_id: str) -> frozenset[str]:
        people: set[str] = set()
        actions = ", ".join("?" for _ in _INVESTIGATION_ACTIONS)
        for (actor_id,) in connection.execute(
            f"SELECT actor_id FROM case_transitions WHERE case_id = ? AND action IN ({actions})",
            (case_id, *_INVESTIGATION_ACTIONS),
        ):
            people.add(actor_id)
        for (assignee,) in connection.execute(
            """
            SELECT assigned_to FROM case_transitions
            WHERE case_id = ? AND assigned_to IS NOT NULL
            UNION SELECT assigned_to FROM cases WHERE case_id = ? AND assigned_to IS NOT NULL
            UNION SELECT owner_id FROM investigation_runs WHERE case_id = ?
            """,
            (case_id, case_id, case_id),
        ):
            people.add(assignee)
        return frozenset(people)

    def _owner_decision(
        self,
        action: CaseAction,
        case_id: str,
        actor_id: str,
        role: CaseRole,
        reason: str,
        draft_version: int,
    ) -> CaseRecord:
        expected_state, allowed_roles, _ = _TRANSITIONS[action]
        if role not in allowed_roles:
            raise CaseTransitionError(f"{role} cannot perform {action}")
        if not actor_id.strip():
            raise CaseTransitionError("A non-empty actor ID is required")
        if not reason.strip():
            raise CaseTransitionError(f"A reason is required for {action}")
        if (
            isinstance(draft_version, bool)
            or not isinstance(draft_version, int)
            or draft_version < 1
        ):
            raise CaseTransitionError("A positive draft version is required")
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._case_row(connection, case_id, action, expected_state)
            if row[1] != "l1_investigator" or row[2] != actor_id:
                raise CaseTransitionError(
                    f"Only the case's assigned L1 investigator may perform {action}"
                )
            self._record_decision(
                connection, case_id, action, role, actor_id, reason, row[2], draft_version
            )
            connection.commit()
        return self.get(case_id)

    def _independent_decision(
        self,
        action: CaseAction,
        case_id: str,
        actor_id: str,
        role: CaseRole,
        reason: str,
        other_investigators: frozenset[str],
    ) -> CaseRecord:
        expected_state, allowed_roles, _ = _TRANSITIONS[action]
        if role not in allowed_roles:
            raise CaseTransitionError(f"{role} cannot perform {action}")
        if not actor_id.strip():
            raise CaseTransitionError("A non-empty actor ID is required")
        if not reason.strip():
            raise CaseTransitionError(f"A reason is required for {action}")
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._case_row(connection, case_id, action, expected_state)
            if actor_id in self._investigators(connection, case_id) | other_investigators:
                raise CaseTransitionError(
                    "Four-eyes: someone who investigated this case cannot decide its escalation"
                )
            proposal = connection.execute(
                """
                SELECT transition_id, draft_version FROM case_transitions
                WHERE case_id = ? AND action = ? ORDER BY transition_id DESC LIMIT 1
                """,
                (case_id, CaseAction.PROPOSE_ESCALATION),
            ).fetchone()
            if action in (CaseAction.APPROVE_MLRO, CaseAction.REJECT_MLRO):
                l2_approver = connection.execute(
                    """
                    SELECT actor_id FROM case_transitions
                    WHERE case_id = ? AND action = ? AND transition_id > ?
                    ORDER BY transition_id DESC LIMIT 1
                    """,
                    (case_id, CaseAction.APPROVE_L2, proposal[0] if proposal else 0),
                ).fetchone()
                if l2_approver is None:
                    raise CaseTransitionError("The MLRO decides only after an L2 approval")
                if l2_approver[0] == actor_id:
                    raise CaseTransitionError(
                        "Four-eyes: the MLRO must be a different person from the approving L2"
                    )
            self._record_decision(
                connection,
                case_id,
                action,
                role,
                actor_id,
                reason,
                row[2],
                proposal[1] if proposal else None,
            )
            connection.commit()
        return self.get(case_id)

    @staticmethod
    def _case_row(
        connection: sqlite3.Connection,
        case_id: str,
        action: CaseAction,
        expected_state: CaseState,
    ) -> tuple:
        row = connection.execute(
            "SELECT state, assigned_role, assigned_to FROM cases WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        if row is None:
            raise CaseTransitionError(f"Unknown case: {case_id}")
        if CaseState(row[0]) != expected_state:
            raise CaseTransitionError(
                f"Cannot perform {action} in state {row[0]}; requires {expected_state}"
            )
        return row

    @staticmethod
    def _record_decision(
        connection: sqlite3.Connection,
        case_id: str,
        action: CaseAction,
        role: CaseRole,
        actor_id: str,
        reason: str,
        assigned_to: str | None,
        draft_version: int | None,
    ) -> None:
        expected_state, _, next_state = _TRANSITIONS[action]
        connection.execute("UPDATE cases SET state = ? WHERE case_id = ?", (next_state, case_id))
        connection.execute(
            """
            INSERT INTO case_transitions
                (case_id, from_state, to_state, action, role, actor_id, occurred_at,
                 reason, assigned_to, draft_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                case_id,
                expected_state,
                next_state,
                action,
                role,
                actor_id,
                datetime.now(UTC).isoformat(),
                reason.strip(),
                assigned_to,
                draft_version,
            ),
        )

    def closure(self, case_id: str) -> CaseClosure | None:
        with sqlite3.connect(self._database_path) as connection:
            row = connection.execute(
                """
                SELECT actor_id, role, reason, draft_version, occurred_at
                FROM case_transitions
                WHERE case_id = ? AND action = ?
                ORDER BY transition_id DESC LIMIT 1
                """,
                (case_id, CaseAction.CLOSE_FALSE_POSITIVE),
            ).fetchone()
        if row is None:
            return None
        return CaseClosure(
            case_id=case_id,
            actor_id=row[0],
            role=row[1],
            reason=row[2],
            draft_version=row[3],
            closed_at=row[4],
        )

    def stop_run(
        self,
        *,
        case_id: str,
        actor_id: str,
        role: CaseRole,
        reason: str,
    ) -> CaseRecord:
        if not reason.strip():
            raise CaseTransitionError("Stopped-run reason is required")
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT state FROM cases WHERE case_id = ?", (case_id,)
            ).fetchone()
            if row is None:
                raise CaseTransitionError(f"Unknown case: {case_id}")
            current_state = CaseState(row[0])
            if current_state in TERMINAL_STATES:
                raise CaseTransitionError("A terminal case cannot enter manual work")
            connection.execute(
                "UPDATE cases SET manual_work = 1 WHERE case_id = ?",
                (case_id,),
            )
            connection.execute(
                """
                INSERT INTO case_transitions
                    (case_id, from_state, to_state, action, role, actor_id, occurred_at, reason, assigned_to)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    case_id,
                    current_state,
                    current_state,
                    CaseAction.STOP_RUN,
                    role,
                    actor_id,
                    datetime.now(UTC).isoformat(),
                    reason,
                ),
            )
            connection.commit()
        return self.get(case_id)

    def add_alert(self, *, case_id: str, alert_id: str, typology: str | None = None) -> CaseRecord:
        if not alert_id.strip():
            raise CaseTransitionError("A non-empty alert ID is required")
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT state, alert_ids_json, typologies_json FROM cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            if row is None:
                raise CaseTransitionError(f"Unknown case: {case_id}")
            state = CaseState(row[0])
            if state in TERMINAL_STATES:
                raise CaseTransitionError(
                    "A new alert cannot be added to a terminal case; create a new case"
                )
            alert_ids = list(json.loads(row[1]))
            if alert_id not in alert_ids:
                alert_ids.append(alert_id)
            typologies = set(json.loads(row[2] or "[]"))
            if typology:
                typologies.add(typology)
            connection.execute(
                "UPDATE cases SET alert_ids_json = ?, typologies_json = ? WHERE case_id = ?",
                (
                    json.dumps(alert_ids, separators=(",", ":")),
                    json.dumps(sorted(typologies), separators=(",", ":")),
                    case_id,
                ),
            )
            connection.commit()
        return self.get(case_id)
