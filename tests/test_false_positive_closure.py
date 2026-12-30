"""HIT-02: the L1 owner closes a case as a false positive alone, on the accepted draft."""

import pytest
from aml_approval import ReviewError
from aml_case import CaseAction, CaseState, CaseTransitionError

from tests.test_draft_review import OWNER, _Setup


def _close(setup, *, actor=OWNER, role="l1_investigator", reason="Bonus payment, documented."):
    return setup.reviews.close_false_positive(
        case_id=setup.case.id, actor_id=actor, role=role, reason=reason
    )


def _accept_close_draft(setup):
    setup.decide(
        "edit",
        reason="Payroll bonus explains the deposits.",
        draft=setup.draft(recommendation="close", confidence="high"),
    )
    return setup.decide("accept", reason="Edited draft is correct.")


def test_owner_closes_alone_and_the_closure_records_user_time_reason_and_version(
    tmp_path,
) -> None:
    setup = _Setup(tmp_path)
    accepted = _accept_close_draft(setup)

    closed = _close(setup)

    assert closed.state == CaseState.CLOSED_FALSE_POSITIVE
    closure = setup.case_store.closure(setup.case.id)
    assert closure.actor_id == OWNER
    assert closure.role == "l1_investigator"
    assert closure.reason == "Bonus payment, documented."
    assert closure.draft_version == accepted.draft_version == 2
    assert closure.closed_at
    events = [e for e in setup.audit.entries if e.event_type == "case.closed_false_positive"]
    assert setup.audit.verify()
    assert [e.payload["draft_version"] for e in events] == [2]
    with pytest.raises(ReviewError, match="Pending review"):
        _close(setup)


def test_closing_needs_an_accepted_draft_that_recommends_close(tmp_path) -> None:
    setup = _Setup(tmp_path)  # the agent draft recommends escalate

    with pytest.raises(ReviewError, match="Accept a draft version"):
        _close(setup)

    setup.decide("accept", reason="Escalation is right.")
    with pytest.raises(ReviewError, match="recommends 'escalate'"):
        _close(setup)

    assert setup.case_store.get(setup.case.id).state == CaseState.PENDING_REVIEW
    assert setup.case_store.closure(setup.case.id) is None


def test_a_rejected_draft_cannot_be_the_basis_for_closure(tmp_path) -> None:
    setup = _Setup(tmp_path)
    setup.decide("reject", reason="Wrong typology.")

    with pytest.raises(ReviewError, match="Accept a draft version"):
        _close(setup)


@pytest.mark.parametrize("reason", ["", "  "])
def test_closure_without_a_reason_is_refused(tmp_path, reason) -> None:
    setup = _Setup(tmp_path)
    _accept_close_draft(setup)

    with pytest.raises(ReviewError, match="reason is required"):
        _close(setup, reason=reason)
    assert setup.case_store.get(setup.case.id).state == CaseState.PENDING_REVIEW


@pytest.mark.parametrize(
    ("actor", "role"),
    [("another-l1", "l1_investigator"), (OWNER, "l2_senior_investigator"), (OWNER, "mlro")],
)
def test_only_the_assigned_l1_owner_may_close(tmp_path, actor, role) -> None:
    setup = _Setup(tmp_path)
    _accept_close_draft(setup)

    with pytest.raises(ReviewError, match="assigned L1"):
        _close(setup, actor=actor, role=role)


def test_case_store_enforces_the_same_rules_without_the_approval_service(tmp_path) -> None:
    setup = _Setup(tmp_path)
    store = setup.case_store

    with pytest.raises(CaseTransitionError, match="Use close_false_positive"):
        store.transition(
            case_id=setup.case.id,
            action=CaseAction.CLOSE_FALSE_POSITIVE,
            role="l1_investigator",
            actor_id=OWNER,
        )
    for kwargs, error in (
        ({"actor_id": "another-l1"}, "assigned L1"),
        ({"role": "l2_senior_investigator"}, "cannot perform"),
        ({"reason": " "}, "reason is required"),
        ({"draft_version": 0}, "positive draft version"),
        ({"draft_version": True}, "positive draft version"),
    ):
        arguments = {
            "case_id": setup.case.id,
            "actor_id": OWNER,
            "role": "l1_investigator",
            "reason": "Documented.",
            "draft_version": 1,
            **kwargs,
        }
        with pytest.raises(CaseTransitionError, match=error):
            store.close_false_positive(**arguments)
    assert store.get(setup.case.id).state == CaseState.PENDING_REVIEW
