"""HIT-03: escalation needs an L2 who did not investigate the case (four-eyes)."""

import sqlite3

import pytest
from aml_approval import ReviewError
from aml_case import CaseAction, CaseState, CaseTransitionError, SQLiteCaseStore

from tests.test_draft_review import OWNER, _Setup

INDEPENDENT_L2 = "l2-independent"


def _propose(setup, *, actor=OWNER, role="l1_investigator", reason="Funnel pattern cited."):
    return setup.reviews.propose_escalation(
        case_id=setup.case.id, actor_id=actor, role=role, reason=reason
    )


def _l2(setup, action, *, actor=INDEPENDENT_L2, role="l2_senior_investigator", reason="Agree."):
    method = getattr(setup.reviews, f"{action}_escalation")
    return method(case_id=setup.case.id, actor_id=actor, role=role, reason=reason)


def _proposed(tmp_path):
    setup = _Setup(tmp_path)  # the agent draft recommends escalate
    setup.decide("accept", reason="Escalation is supported.")
    _propose(setup)
    return setup


def _last_transition(store: SQLiteCaseStore, case_id: str):
    with sqlite3.connect(store._database_path) as connection:
        return connection.execute(
            "SELECT action, role, actor_id, reason, draft_version, from_state, to_state "
            "FROM case_transitions WHERE case_id = ? ORDER BY transition_id DESC LIMIT 1",
            (case_id,),
        ).fetchone()


def test_independent_l2_approves_and_the_case_waits_for_the_mlro(tmp_path) -> None:
    setup = _proposed(tmp_path)
    assert setup.case_store.get(setup.case.id).state == CaseState.L2_REVIEW
    assert _last_transition(setup.case_store, setup.case.id)[:5] == (
        "propose_escalation",
        "l1_investigator",
        OWNER,
        "Funnel pattern cited.",
        1,
    )

    approved = _l2(setup, "approve", reason="Independent review agrees.")

    assert approved.state == CaseState.MLRO_REVIEW
    assert _last_transition(setup.case_store, setup.case.id) == (
        "approve_l2",
        "l2_senior_investigator",
        INDEPENDENT_L2,
        "Independent review agrees.",
        1,
        "L2 review",
        "MLRO review",
    )
    assert setup.audit.verify()
    assert [e.event_type for e in setup.audit.entries][-2:] == [
        "escalation.proposed",
        "escalation.approved_l2",
    ]


def test_self_approval_by_the_investigating_owner_is_refused(tmp_path) -> None:
    setup = _proposed(tmp_path)

    with pytest.raises(CaseTransitionError, match="Four-eyes"):
        _l2(setup, "approve", actor=OWNER)
    assert setup.case_store.get(setup.case.id).state == CaseState.L2_REVIEW


def test_the_l2_who_only_assigned_the_case_is_independent(tmp_path) -> None:
    setup = _proposed(tmp_path)  # "l2-1" assigned the case but did not work it

    assert _l2(setup, "approve", actor="l2-1").state == CaseState.MLRO_REVIEW


def test_an_l2_who_requested_information_on_the_case_cannot_approve(tmp_path) -> None:
    setup = _Setup(tmp_path)
    store = setup.case_store
    store.transition(
        case_id=setup.case.id,
        action=CaseAction.REQUEST_INFORMATION,
        role="l2_senior_investigator",
        actor_id="l2-worked-it",
    )
    store.transition(
        case_id=setup.case.id,
        action=CaseAction.RETURN_TO_REVIEW,
        role="l1_investigator",
        actor_id=OWNER,
    )
    store.transition(
        case_id=setup.case.id,
        action=CaseAction.SUBMIT_DRAFT,
        role="l1_investigator",
        actor_id=OWNER,
    )
    setup.decide("accept")
    _propose(setup)

    assert "l2-worked-it" in store.investigators(setup.case.id)
    with pytest.raises(CaseTransitionError, match="Four-eyes"):
        _l2(setup, "approve", actor="l2-worked-it")


def test_a_former_assignee_now_acting_as_l2_cannot_approve(tmp_path) -> None:
    store = SQLiteCaseStore(tmp_path / "cases.sqlite")
    store.create(case_id="case-1", customer_id="customer-1", alert_ids=("alert-1",))
    store.transition(
        case_id="case-1",
        action=CaseAction.ASSIGN,
        role="l2_senior_investigator",
        actor_id="l2-1",
        assigned_to="former-l1",
    )
    store.transition(
        case_id="case-1",
        action=CaseAction.REASSIGN,
        role="l2_senior_investigator",
        actor_id="l2-1",
        assigned_to="l1-1",
    )
    for action in (CaseAction.START_RUN, CaseAction.SUBMIT_DRAFT):
        store.transition(case_id="case-1", action=action, role="l1_investigator", actor_id="l1-1")
    store.propose_escalation(
        case_id="case-1",
        actor_id="l1-1",
        role="l1_investigator",
        reason="Escalate.",
        draft_version=1,
    )

    assert store.investigators("case-1") == {"former-l1", "l1-1"}
    with pytest.raises(CaseTransitionError, match="Four-eyes"):
        store.approve_escalation(
            case_id="case-1", actor_id="former-l1", role="l2_senior_investigator", reason="Ok."
        )
    # People known only to another service are excluded too.
    with pytest.raises(CaseTransitionError, match="Four-eyes"):
        store.approve_escalation(
            case_id="case-1",
            actor_id="l2-reviewer",
            role="l2_senior_investigator",
            reason="Ok.",
            other_investigators=frozenset({"l2-reviewer"}),
        )


def test_draft_reviewers_are_passed_to_the_four_eyes_check(tmp_path) -> None:
    setup = _proposed(tmp_path)

    assert setup.reviews.reviewers(setup.case.id) == {OWNER}


def test_independent_l2_rejects_with_a_reason_and_the_case_returns_to_review(tmp_path) -> None:
    setup = _proposed(tmp_path)

    with pytest.raises(CaseTransitionError, match="reason is required"):
        _l2(setup, "reject", reason="  ")
    with pytest.raises(CaseTransitionError, match="Four-eyes"):
        _l2(setup, "reject", actor=OWNER, reason="Mine.")
    rejected = _l2(setup, "reject", reason="Counterparty evidence is missing.")

    assert rejected.state == CaseState.PENDING_REVIEW
    assert _last_transition(setup.case_store, setup.case.id)[:5] == (
        "reject_l2",
        "l2_senior_investigator",
        INDEPENDENT_L2,
        "Counterparty evidence is missing.",
        1,
    )


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_only_an_l2_may_decide_an_escalation(tmp_path, action) -> None:
    setup = _proposed(tmp_path)

    for role in ("l1_investigator", "mlro"):
        with pytest.raises(CaseTransitionError, match="cannot perform"):
            _l2(setup, action, role=role)


def test_proposal_needs_the_owner_a_reason_and_an_accepted_escalate_draft(tmp_path) -> None:
    setup = _Setup(tmp_path)

    with pytest.raises(ReviewError, match="Accept a draft version"):
        _propose(setup)
    setup.decide("edit", reason="Benign.", draft=setup.draft(recommendation="close"))
    setup.decide("accept")
    with pytest.raises(ReviewError, match="recommends 'close'"):
        _propose(setup)
    with pytest.raises(ReviewError, match="reason is required"):
        _propose(setup, reason="")
    with pytest.raises(ReviewError, match="assigned L1"):
        _propose(setup, actor="another-l1")
    assert setup.case_store.get(setup.case.id).state == CaseState.PENDING_REVIEW


def test_approval_outside_l2_review_is_refused(tmp_path) -> None:
    setup = _Setup(tmp_path)

    with pytest.raises(CaseTransitionError, match="requires L2 review"):
        _l2(setup, "approve")


@pytest.mark.parametrize(
    "action", [CaseAction.PROPOSE_ESCALATION, CaseAction.APPROVE_L2, CaseAction.REJECT_L2]
)
def test_generic_transition_cannot_bypass_the_escalation_rules(tmp_path, action) -> None:
    setup = _proposed(tmp_path)

    with pytest.raises(CaseTransitionError, match="Use "):
        setup.case_store.transition(
            case_id=setup.case.id,
            action=action,
            role="l2_senior_investigator",
            actor_id=OWNER,
        )
