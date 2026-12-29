import pytest
from aml_case import (
    CaseAction,
    CaseState,
    CaseTransitionError,
    SQLiteCaseStore,
)


def _store(tmp_path):
    return SQLiteCaseStore(str(tmp_path / "cases.sqlite"))


def test_case_transitions_cover_review_escalation_and_terminal_states(tmp_path) -> None:
    store = _store(tmp_path)
    store.create(case_id="case-1", customer_id="customer-1", alert_ids=("alert-1",))

    assigned = store.transition(
        case_id="case-1",
        action=CaseAction.ASSIGN,
        role="l2_senior_investigator",
        actor_id="l2-1",
        assigned_to="l1-1",
    )
    assert assigned.state == CaseState.ASSIGNED
    assert assigned.assigned_to == "l1-1"

    in_review = store.transition(
        case_id="case-1",
        action=CaseAction.START_RUN,
        role="l1_investigator",
        actor_id="l1-1",
    )
    assert in_review.state == CaseState.IN_REVIEW

    pending = store.transition(
        case_id="case-1",
        action=CaseAction.SUBMIT_DRAFT,
        role="l1_investigator",
        actor_id="l1-1",
    )
    assert pending.state == CaseState.PENDING_REVIEW

    l2 = store.transition(
        case_id="case-1",
        action=CaseAction.PROPOSE_ESCALATION,
        role="l1_investigator",
        actor_id="l1-1",
    )
    assert l2.state == CaseState.L2_REVIEW

    rejected_l2 = store.transition(
        case_id="case-1",
        action=CaseAction.REJECT_L2,
        role="l2_senior_investigator",
        actor_id="l2-1",
        reason="Evidence is not sufficient",
    )
    assert rejected_l2.state == CaseState.PENDING_REVIEW

    escalated_again = store.transition(
        case_id="case-1",
        action=CaseAction.PROPOSE_ESCALATION,
        role="l1_investigator",
        actor_id="l1-1",
    )
    store.transition(
        case_id="case-1",
        action=CaseAction.APPROVE_L2,
        role="l2_senior_investigator",
        actor_id="l2-1",
    )
    mlro_review = store.get("case-1")
    assert mlro_review is not None
    assert mlro_review.state == CaseState.MLRO_REVIEW

    rejected_mlro = store.transition(
        case_id="case-1",
        action=CaseAction.REJECT_MLRO,
        role="mlro",
        actor_id="mlro-1",
        reason="Request more evidence",
    )
    assert rejected_mlro.state == CaseState.PENDING_REVIEW

    escalated_again = store.transition(
        case_id="case-1",
        action=CaseAction.PROPOSE_ESCALATION,
        role="l1_investigator",
        actor_id="l1-1",
    )
    assert escalated_again.state == CaseState.L2_REVIEW


def test_stop_run_is_a_flag_and_preserves_case_state(tmp_path) -> None:
    store = _store(tmp_path)
    store.create(case_id="case-1", customer_id="customer-1", alert_ids=("alert-1",))
    store.transition(
        case_id="case-1",
        action=CaseAction.ASSIGN,
        role="l1_investigator",
        actor_id="l1-1",
        assigned_to="l1-1",
    )
    store.transition(
        case_id="case-1",
        action=CaseAction.START_RUN,
        role="l1_investigator",
        actor_id="l1-1",
    )

    stopped = store.stop_run(
        case_id="case-1",
        role="l1_investigator",
        actor_id="l1-1",
        reason="Per-run limit reached",
    )

    assert stopped.state == CaseState.IN_REVIEW
    assert stopped.manual_work is True


def test_new_alert_stays_on_open_case_and_requires_new_case_after_close(tmp_path) -> None:
    store = _store(tmp_path)
    store.create(case_id="case-1", customer_id="customer-1", alert_ids=("alert-1",))

    updated = store.add_alert(case_id="case-1", alert_id="alert-2")
    assert updated.alert_ids == ("alert-1", "alert-2")

    store.transition(
        case_id="case-1",
        action=CaseAction.ASSIGN,
        role="l1_investigator",
        actor_id="l1-1",
        assigned_to="l1-1",
    )
    store.transition(
        case_id="case-1",
        action=CaseAction.START_RUN,
        role="l1_investigator",
        actor_id="l1-1",
    )
    store.transition(
        case_id="case-1",
        action=CaseAction.SUBMIT_DRAFT,
        role="l1_investigator",
        actor_id="l1-1",
    )
    updated = store.add_alert(case_id="case-1", alert_id="alert-3")
    assert updated.state == CaseState.PENDING_REVIEW
    assert updated.alert_ids == ("alert-1", "alert-2", "alert-3")

    store.transition(
        case_id="case-1",
        action=CaseAction.CLOSE_FALSE_POSITIVE,
        role="l1_investigator",
        actor_id="l1-1",
        reason="False positive confirmed",
    )
    with pytest.raises(CaseTransitionError, match="terminal case"):
        store.add_alert(case_id="case-1", alert_id="alert-4")


def test_info_request_and_role_boundaries_are_enforced(tmp_path) -> None:
    store = _store(tmp_path)
    store.create(case_id="case-1", customer_id="customer-1", alert_ids=("alert-1",))
    store.transition(
        case_id="case-1",
        action=CaseAction.ASSIGN,
        role="l1_investigator",
        actor_id="l1-1",
        assigned_to="l1-1",
    )
    store.transition(
        case_id="case-1",
        action=CaseAction.START_RUN,
        role="l1_investigator",
        actor_id="l1-1",
    )
    store.transition(
        case_id="case-1",
        action=CaseAction.SUBMIT_DRAFT,
        role="l1_investigator",
        actor_id="l1-1",
    )

    info = store.transition(
        case_id="case-1",
        action=CaseAction.REQUEST_INFORMATION,
        role="l2_senior_investigator",
        actor_id="l2-1",
        reason="Missing source evidence",
    )
    assert info.state == CaseState.INFO_REQUESTED
    returned = store.transition(
        case_id="case-1",
        action=CaseAction.RETURN_TO_REVIEW,
        role="l1_investigator",
        actor_id="l1-1",
    )
    assert returned.state == CaseState.IN_REVIEW

    with pytest.raises(CaseTransitionError, match="cannot perform"):
        store.transition(
            case_id="case-1",
            action=CaseAction.CLOSE_FALSE_POSITIVE,
            role="mlro",
            actor_id="mlro-1",
        )
