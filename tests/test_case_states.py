import pytest
from aml_case import (
    CaseAction,
    CaseState,
    CaseTransitionError,
    InvestigationRun,
    RunStatus,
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

    l2 = store.propose_escalation(
        case_id="case-1",
        role="l1_investigator",
        actor_id="l1-1",
        reason="Funnel pattern is cited.",
        draft_version=1,
    )
    assert l2.state == CaseState.L2_REVIEW

    rejected_l2 = store.reject_escalation(
        case_id="case-1",
        role="l2_senior_investigator",
        actor_id="l2-1",
        reason="Evidence is not sufficient",
    )
    assert rejected_l2.state == CaseState.PENDING_REVIEW

    escalated_again = store.propose_escalation(
        case_id="case-1",
        role="l1_investigator",
        actor_id="l1-1",
        reason="Added counterparty evidence.",
        draft_version=2,
    )
    store.approve_escalation(
        case_id="case-1",
        role="l2_senior_investigator",
        actor_id="l2-1",
        reason="Independent review agrees.",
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

    escalated_again = store.propose_escalation(
        case_id="case-1",
        role="l1_investigator",
        actor_id="l1-1",
        reason="MLRO evidence added.",
        draft_version=3,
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

    store.close_false_positive(
        case_id="case-1",
        role="l1_investigator",
        actor_id="l1-1",
        reason="False positive confirmed",
        draft_version=1,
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
        store.close_false_positive(
            case_id="case-1",
            role="mlro",
            actor_id="mlro-1",
            reason="Not mine to close.",
            draft_version=1,
        )


def test_assignment_queue_and_l2_reassignment(tmp_path) -> None:
    store = _store(tmp_path)
    store.create(case_id="case-1", customer_id="customer-1", alert_ids=("alert-1",))
    store.create(case_id="case-2", customer_id="customer-2", alert_ids=("alert-2",))

    assert {record.case_id for record in store.list_unassigned()} == {"case-1", "case-2"}

    assigned = store.transition(
        case_id="case-1",
        action=CaseAction.ASSIGN,
        role="l2_senior_investigator",
        actor_id="l2-1",
        assigned_to="l1-old",
        reason="Initial workload assignment",
    )
    assert assigned.assigned_role == "l1_investigator"
    assert assigned.assigned_to == "l1-old"
    assert [record.case_id for record in store.list_assigned("l1-old")] == ["case-1"]
    assert [record.case_id for record in store.list_unassigned()] == ["case-2"]

    reassigned = store.transition(
        case_id="case-1",
        action=CaseAction.REASSIGN,
        role="l2_senior_investigator",
        actor_id="l2-2",
        assigned_to="l1-new",
        reason="Coverage change",
    )
    assert reassigned.assigned_role == "l1_investigator"
    assert reassigned.assigned_to == "l1-new"
    assert [record.case_id for record in store.list_assigned("l1-old")] == []
    assert [record.case_id for record in store.list_assigned("l1-new")] == ["case-1"]

    history = store.assignment_history("case-1")
    assert [event["action"] for event in history] == ["assign", "reassign"]
    assert history[0]["role"] == "l2_senior_investigator"
    assert history[1]["actor_id"] == "l2-2"
    assert history[0]["assigned_to"] == "l1-old"
    assert history[1]["assigned_to"] == "l1-new"


def test_assignment_role_limits_and_terminal_reassignment(tmp_path) -> None:
    store = _store(tmp_path)
    store.create(case_id="case-1", customer_id="customer-1", alert_ids=("alert-1",))

    with pytest.raises(CaseTransitionError, match="Only L2"):
        store.transition(
            case_id="case-1",
            action=CaseAction.REASSIGN,
            role="l1_investigator",
            actor_id="l1-1",
            assigned_to="l1-2",
        )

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
    store.close_false_positive(
        case_id="case-1",
        role="l1_investigator",
        actor_id="l1-1",
        reason="False positive confirmed",
        draft_version=1,
    )

    with pytest.raises(CaseTransitionError, match="terminal case"):
        store.transition(
            case_id="case-1",
            action=CaseAction.REASSIGN,
            role="l2_senior_investigator",
            actor_id="l2-1",
            assigned_to="l1-2",
        )


def test_assigned_owner_starts_run_and_run_is_persisted(tmp_path) -> None:
    store = _store(tmp_path)
    store.create(case_id="case-1", customer_id="customer-1", alert_ids=("alert-1",))
    store.transition(
        case_id="case-1",
        action=CaseAction.ASSIGN,
        role="l1_investigator",
        actor_id="l1-1",
        assigned_to="l1-1",
    )

    run = store.start_investigation_run(
        run_id="run-1",
        case_id="case-1",
        owner_id="l1-1",
        reason="Owner accepted the case",
    )

    assert isinstance(run, InvestigationRun)
    assert run.case_id == "case-1"
    assert run.owner_id == "l1-1"
    assert run.status == RunStatus.RUNNING
    assert store.get_run("run-1") == run
    assert store.get("case-1").state == CaseState.IN_REVIEW
    assert [event["action"] for event in store.assignment_history("case-1")] == ["assign"]


def test_non_owner_unassigned_and_duplicate_active_runs_are_rejected(tmp_path) -> None:
    store = _store(tmp_path)
    store.create(case_id="case-1", customer_id="customer-1", alert_ids=("alert-1",))

    with pytest.raises(CaseTransitionError, match="must be Assigned"):
        store.start_investigation_run(
            run_id="run-1",
            case_id="case-1",
            owner_id="l1-1",
        )

    store.transition(
        case_id="case-1",
        action=CaseAction.ASSIGN,
        role="l2_senior_investigator",
        actor_id="l2-1",
        assigned_to="l1-1",
    )
    with pytest.raises(CaseTransitionError, match="assigned L1"):
        store.start_investigation_run(
            run_id="run-1",
            case_id="case-1",
            owner_id="l1-other",
        )

    store.start_investigation_run(
        run_id="run-1",
        case_id="case-1",
        owner_id="l1-1",
    )
    store.create(case_id="case-2", customer_id="customer-2", alert_ids=("alert-2",))
    store.transition(
        case_id="case-2",
        action=CaseAction.ASSIGN,
        role="l1_investigator",
        actor_id="l1-1",
        assigned_to="l1-1",
    )
    with pytest.raises(CaseTransitionError, match="Run ID already exists"):
        store.start_investigation_run(
            run_id="run-1",
            case_id="case-2",
            owner_id="l1-1",
        )
    with pytest.raises(CaseTransitionError, match="active investigation run"):
        store.start_investigation_run(
            run_id="run-2",
            case_id="case-1",
            owner_id="l1-1",
        )
