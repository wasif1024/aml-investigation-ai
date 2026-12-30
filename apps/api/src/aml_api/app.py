"""The people-facing HTTP API. Every route checks the caller's role (NFR-07, deny by default).

UI-01 queue access follows the SRS roles: L2, the MLRO and the auditor see every case; an L1
investigator sees only their own cases; the governance officer and the platform admin have
no case-content access, so they are refused.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Literal

from aml_case import CaseState, CaseTransitionError, SQLiteCaseStore, case_age_days
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel

from .auth import AuthError, KeycloakTokenVerifier, Principal

ALL_CASES_ROLES = frozenset({"l2_senior_investigator", "mlro", "auditor"})
OWN_CASES_ROLES = frozenset({"l1_investigator"})


class QueueCase(BaseModel):
    case_id: str
    state: str
    owner: str | None
    typologies: list[str]
    opened_at: str | None
    age_days: int | None
    alert_count: int
    manual_work: bool


class QueueCounts(BaseModel):
    state: dict[str, int]
    typology: dict[str, int]
    owner: dict[str, int]


class QueueResponse(BaseModel):
    total: int
    counts: QueueCounts
    cases: list[QueueCase]


def create_app(
    *,
    cases: SQLiteCaseStore,
    verifier: KeycloakTokenVerifier,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FastAPI:
    app = FastAPI(title="AML Investigation AI API", docs_url=None, redoc_url=None)

    def principal(request: Request) -> Principal:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.casefold() != "bearer" or not token:
            raise HTTPException(401, "A bearer token is required")
        try:
            return verifier.verify(token)
        except AuthError as error:
            raise HTTPException(401, str(error)) from error

    @app.get("/api/cases", response_model=QueueResponse)
    def queue(
        caller: Annotated[Principal, Depends(principal)],
        state: Annotated[CaseState | None, Query()] = None,
        owner: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
        unassigned: bool = False,
        typology: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
        min_age_days: Annotated[int | None, Query(ge=0, le=3650)] = None,
        max_age_days: Annotated[int | None, Query(ge=0, le=3650)] = None,
        sort: Literal["oldest", "newest"] = "oldest",
    ) -> QueueResponse:
        if caller.roles & ALL_CASES_ROLES:
            pass
        elif caller.roles & OWN_CASES_ROLES:
            if unassigned or (owner is not None and owner != caller.user_id):
                raise HTTPException(403, "An L1 investigator sees only their own cases")
            owner = caller.user_id
        else:
            raise HTTPException(403, "This role has no access to case content")

        now = clock()
        try:
            result = cases.queue(
                state=state,
                owner=owner,
                unassigned=unassigned,
                typology=typology,
                min_age_days=min_age_days,
                max_age_days=max_age_days,
                now=now,
            )
        except CaseTransitionError as error:
            raise HTTPException(422, str(error)) from error
        rows = [
            QueueCase(
                case_id=record.case_id,
                state=str(record.state),
                owner=record.assigned_to,
                typologies=list(record.typologies),
                opened_at=record.opened_at,
                age_days=case_age_days(record, now),
                alert_count=len(record.alert_ids),
                manual_work=record.manual_work,
            )
            for record in result.cases
        ]
        if sort == "newest":
            rows.reverse()
        return QueueResponse(
            total=result.total,
            counts=QueueCounts(
                state=dict(result.by_state),
                typology=dict(result.by_typology),
                owner=dict(result.by_owner),
            ),
            cases=rows,
        )

    return app
