import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class PendingDraftRecord:
    run_id: str
    case_id: str
    status: Literal["Pending review"]
    submitted_at: str
    draft: Mapping[str, Any]


class PendingDraftStore(Protocol):
    def save_pending(
        self, run_id: str, case_id: str, draft: Mapping[str, Any]
    ) -> PendingDraftRecord: ...

    def get_pending(self, run_id: str, case_id: str) -> PendingDraftRecord | None: ...


class SQLitePendingDraftStore:
    def __init__(self, database_path: str | Path):
        self._database_path = str(database_path)
        if not self._database_path or self._database_path == ":memory:":
            raise ValueError("SQLitePendingDraftStore requires a persistent, file-backed database")
        with sqlite3.connect(self._database_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_drafts (
                    run_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status = 'Pending review'),
                    submitted_at TEXT NOT NULL,
                    draft_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, case_id)
                )
                """
            )

    def save_pending(
        self, run_id: str, case_id: str, draft: Mapping[str, Any]
    ) -> PendingDraftRecord:
        draft_json = json.dumps(dict(draft), sort_keys=True, separators=(",", ":"), allow_nan=False)
        submitted_at = datetime.now(UTC).isoformat()
        with sqlite3.connect(self._database_path) as connection:
            connection.execute(
                """
                INSERT INTO pending_drafts (run_id, case_id, status, submitted_at, draft_json)
                VALUES (?, ?, 'Pending review', ?, ?)
                """,
                (run_id, case_id, submitted_at, draft_json),
            )
        return PendingDraftRecord(
            run_id=run_id,
            case_id=case_id,
            status="Pending review",
            submitted_at=submitted_at,
            draft=json.loads(draft_json),
        )

    def get_pending(self, run_id: str, case_id: str) -> PendingDraftRecord | None:
        with sqlite3.connect(self._database_path) as connection:
            row = connection.execute(
                """
                SELECT status, submitted_at, draft_json
                FROM pending_drafts
                WHERE run_id = ? AND case_id = ?
                """,
                (run_id, case_id),
            ).fetchone()
        if row is None:
            return None
        if row[0] != "Pending review":
            raise ValueError("Stored draft has an invalid review status")
        draft = json.loads(row[2])
        if not isinstance(draft, dict):
            raise TypeError("Stored draft payload must be a JSON object")
        return PendingDraftRecord(
            run_id=run_id,
            case_id=case_id,
            status="Pending review",
            submitted_at=row[1],
            draft=draft,
        )
