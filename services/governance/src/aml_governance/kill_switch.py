"""GOV-03: the governance officer switches agent investigations off or on, globally.

The switch is an append-only event log; its state is the latest event. With no events,
investigations are on. Readers (the case service and the agent runtime) call
``is_enabled`` before every new run and every agent step.
"""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

GOVERNANCE_OFFICER = "governance_officer"


class KillSwitchError(PermissionError):
    """A switch change was refused."""


class GovernanceAuditSink(Protocol):
    """Matches ``HashChainedAuditLog.append``."""

    def append(self, event_type: str, payload: dict[str, Any]) -> Any: ...


@dataclass(frozen=True)
class SwitchEvent:
    event_id: str
    enabled: bool
    actor_id: str
    role: str
    reason: str
    occurred_at: str


class SQLiteKillSwitch:
    def __init__(self, database_path: str | Path, audit: GovernanceAuditSink | None = None):
        self._database_path = str(database_path)
        if not self._database_path or self._database_path == ":memory:":
            raise ValueError("SQLiteKillSwitch requires a persistent, file-backed database")
        self._audit = audit
        with sqlite3.connect(self._database_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS kill_switch_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                    actor_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
                    occurred_at TEXT NOT NULL
                )
                """
            )
            for operation in ("UPDATE", "DELETE"):
                connection.execute(
                    f"""
                    CREATE TRIGGER IF NOT EXISTS kill_switch_events_no_{operation.lower()}
                    BEFORE {operation} ON kill_switch_events
                    BEGIN SELECT RAISE(ABORT, 'kill_switch_events is append-only'); END
                    """
                )

    def is_enabled(self) -> bool:
        with sqlite3.connect(self._database_path) as connection:
            row = connection.execute(
                "SELECT enabled FROM kill_switch_events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
        return True if row is None else bool(row[0])

    def switch_off(self, *, actor_id: str, role: str, reason: str) -> SwitchEvent:
        """Stop all agent investigations: new runs are refused, running ones stop."""
        return self._switch(False, actor_id, role, reason)

    def switch_on(self, *, actor_id: str, role: str, reason: str) -> SwitchEvent:
        return self._switch(True, actor_id, role, reason)

    def history(self) -> tuple[SwitchEvent, ...]:
        with sqlite3.connect(self._database_path) as connection:
            rows = connection.execute(
                """
                SELECT event_id, enabled, actor_id, role, reason, occurred_at
                FROM kill_switch_events ORDER BY sequence
                """
            ).fetchall()
        return tuple(
            SwitchEvent(row[0], bool(row[1]), row[2], row[3], row[4], row[5]) for row in rows
        )

    def _switch(self, enabled: bool, actor_id: str, role: str, reason: str) -> SwitchEvent:
        if role != GOVERNANCE_OFFICER:
            raise KillSwitchError("Only the governance officer may switch agent investigations")
        if not actor_id.strip():
            raise KillSwitchError("A non-empty actor ID is required")
        if not reason.strip():
            raise KillSwitchError("A reason is required to change the agent switch")
        event = SwitchEvent(
            event_id=str(uuid4()),
            enabled=enabled,
            actor_id=actor_id,
            role=role,
            reason=reason.strip(),
            occurred_at=datetime.now(UTC).isoformat(),
        )
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT enabled FROM kill_switch_events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            current = True if row is None else bool(row[0])
            if current == enabled:
                raise KillSwitchError(
                    f"Agent investigations are already switched {'on' if enabled else 'off'}"
                )
            connection.execute(
                """
                INSERT INTO kill_switch_events
                    (event_id, enabled, actor_id, role, reason, occurred_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (event.event_id, int(enabled), actor_id, role, event.reason, event.occurred_at),
            )
            if self._audit is not None:
                self._audit.append(
                    "kill_switch.switched_on" if enabled else "kill_switch.switched_off",
                    {
                        "control": "GOV-03",
                        "event_id": event.event_id,
                        "actor_id": actor_id,
                        "role": role,
                        "reason": event.reason,
                    },
                )
            connection.commit()
        return event
