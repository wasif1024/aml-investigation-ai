"""HIT-01: accept, edit or reject the agent draft; reasons required; edits re-checked."""

import asyncio
import sqlite3

import pytest
from aml_approval import ReviewAction, ReviewError, SQLiteDraftReviewStore
from aml_case import CaseAction, CaseState, SQLiteCaseStore
from aml_mcp_gateway.drafts import SQLitePendingDraftStore
from aml_mcp_gateway.gateway import AgentIdentity, ToolDenied, ToolGateway
from aml_mcp_gateway.synthetic_backend import SyntheticDatasetToolBackend
from aml_phase1 import DetectionEngine, HashChainedAuditLog, generate_dataset, load_rules

from tests.test_secure_agent_foundation import _AuditSink, _protector

RUN_ID = "run-review"
OWNER = "l1-owner"


class _Setup:
    def __init__(self, tmp_path, *, submit: bool = True):
        self.dataset = generate_dataset(2026)
        rules = load_rules("config/detection-rules.yaml")
        engine = DetectionEngine(rules, require_approved=False)
        self.alerts = engine.detect(self.dataset)
        self.cases = engine.group_into_cases(self.alerts)
        self.case, self.other_case = self.cases[:2]
        self.alert = next(a for a in self.alerts if a.id in self.case.alert_ids)
        self.transaction = next(
            t for t in self.dataset.transactions if t.id == self.alert.evidence_ids[0]
        )
        protector = _protector()
        self.drafts = SQLitePendingDraftStore(tmp_path / "drafts.sqlite")
        self.backend = SyntheticDatasetToolBackend(
            self.dataset, self.cases, self.alerts, rules, lambda _: protector, self.drafts
        )
        self.tool_audit = _AuditSink()
        self.gateway = ToolGateway(self.backend, self.tool_audit, lambda _: protector)

        self.case_store = SQLiteCaseStore(tmp_path / "cases.sqlite")
        self.case_store.create(
            case_id=self.case.id, customer_id=self.case.customer_id, alert_ids=("a",)
        )
        self.case_store.transition(
            case_id=self.case.id,
            action=CaseAction.ASSIGN,
            role="l2_senior_investigator",
            actor_id="l2-1",
            assigned_to=OWNER,
        )
        self.case_store.start_investigation_run(run_id=RUN_ID, case_id=self.case.id, owner_id=OWNER)
        self.audit = HashChainedAuditLog()
        self.reviews = SQLiteDraftReviewStore(
            tmp_path / "reviews.sqlite", self.case_store, self.backend, self.audit
        )
        if submit:
            self.submit_agent_draft()

    def draft(self, **changes):
        return {
            "claims": [
                {
                    "type": "transaction_amount",
                    "evidence_id": self.transaction.id,
                    "amount_minor": self.transaction.amount_minor,
                },
                {"type": "alert_rule", "evidence_id": self.alert.id, "rule_id": self.alert.rule_id},
            ],
            "recommendation": "escalate",
            "confidence": "medium",
            "limitations": ["case_scoped_evidence"],
            **changes,
        }

    def submit_agent_draft(self):
        asyncio.run(
            self.gateway.invoke(
                AgentIdentity("lead", RUN_ID, self.case.id),
                "submit_draft",
                {"case_id": self.case.id, "draft": self.draft()},
            )
        )
        self.case_store.transition(
            case_id=self.case.id,
            action=CaseAction.SUBMIT_DRAFT,
            role="l1_investigator",
            actor_id=OWNER,
        )
        record = self.drafts.get_pending(RUN_ID, self.case.id)
        return self.reviews.import_agent_draft(
            case_id=self.case.id, run_id=RUN_ID, draft=record.draft
        )

    def decide(self, action, *, actor=OWNER, role="l1_investigator", reason="Checked.", **kw):
        method = getattr(self.reviews, action)
        return method(case_id=self.case.id, actor_id=actor, role=role, reason=reason, **kw)

    def audited(self):
        assert self.audit.verify()
        return [e.payload for e in self.audit.entries if e.event_type == "draft.decision"]


def test_owner_accepts_the_agent_draft_and_the_decision_is_final(tmp_path) -> None:
    setup = _Setup(tmp_path)

    decision = setup.decide("accept", reason="Evidence matches the alert.")

    assert decision.action == ReviewAction.ACCEPT
    assert decision.draft_version == 1
    assert decision.recommendation_changed is False
    assert setup.reviews.decisions(setup.case.id) == (decision,)
    [event] = setup.audited()
    assert event["action"] == "accept" and event["reason"] == "Evidence matches the alert."
    for action, extra in (("accept", {}), ("reject", {}), ("edit", {"draft": setup.draft()})):
        with pytest.raises(ReviewError, match="final"):
            setup.decide(action, **extra)


@pytest.mark.parametrize("action", ["accept", "reject", "edit"])
@pytest.mark.parametrize("reason", ["", "   "])
def test_every_decision_without_a_reason_is_refused(tmp_path, action, reason) -> None:
    setup = _Setup(tmp_path)
    extra = {"draft": setup.draft()} if action == "edit" else {}

    with pytest.raises(ReviewError, match="reason is required"):
        setup.decide(action, reason=reason, **extra)

    assert setup.reviews.decisions(setup.case.id) == ()
    assert len(setup.reviews.versions(setup.case.id)) == 1
    assert setup.audited() == []


def test_edit_that_changes_the_recommendation_is_rechecked_and_versioned(tmp_path) -> None:
    setup = _Setup(tmp_path)
    edited = setup.draft(
        recommendation="request_information",
        confidence="low",
        limitations=["case_scoped_evidence", "no_expected_activity_baseline"],
    )

    decision = setup.decide("edit", reason="Profile baseline is missing.", draft=edited)

    assert decision.action == ReviewAction.EDIT
    assert decision.recommendation_changed is True
    assert decision.draft_version == 2
    agent, human = setup.reviews.versions(setup.case.id)
    assert (agent.source, human.source) == ("agent", "l1_edit")
    assert human.author_id == OWNER and human.run_id == RUN_ID
    assert human.draft == setup.backend.render_draft(
        case_id=setup.case.id, run_id=RUN_ID, draft=edited
    )
    assert human.draft["conclusion"].startswith(
        "Recommendation: Request more information before a decision."
    )
    # The edited version can then be accepted.
    assert setup.decide("accept").draft_version == 2
    assert [e["action"] for e in setup.audited()] == ["edit", "accept"]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("wrong_amount", "does not match"),
        ("other_case_citation", "current-case transaction"),
        ("missing_limitations", "schema validation"),
        ("free_text_limitation", "schema validation"),
        ("free_text_summary", "schema validation"),
    ],
)
def test_edit_must_pass_the_same_checks_as_the_agent_draft(tmp_path, change, error) -> None:
    setup = _Setup(tmp_path)
    other_alert = next(a for a in setup.alerts if a.id in setup.other_case.alert_ids)
    claim = setup.draft()["claims"][0]
    edits = {
        "wrong_amount": {"claims": [{**claim, "amount_minor": claim["amount_minor"] + 1}]},
        "other_case_citation": {"claims": [{**claim, "evidence_id": other_alert.evidence_ids[0]}]},
        "missing_limitations": {"limitations": []},
        "free_text_limitation": {"limitations": [f"Customer {setup.case.customer_id}"]},
        "free_text_summary": {"summary": "The customer is clearly laundering money."},
    }

    with pytest.raises(ToolDenied, match=error):
        setup.decide("edit", reason="Correcting.", draft=setup.draft(**edits[change]))

    assert len(setup.reviews.versions(setup.case.id)) == 1
    assert setup.reviews.decisions(setup.case.id) == ()
    assert setup.audited() == []


def test_reject_then_write_a_replacement_draft(tmp_path) -> None:
    setup = _Setup(tmp_path)

    rejected = setup.decide("reject", reason="Draft misses the funnel pattern.")
    assert rejected.recommendation_changed is True
    with pytest.raises(ReviewError, match="already rejected"):
        setup.decide("accept")

    replacement = setup.decide("edit", reason="Written by hand.", draft=setup.draft())
    assert replacement.draft_version == 2
    assert replacement.recommendation_changed is False
    assert setup.decide("accept").draft_version == 2


@pytest.mark.parametrize(
    ("actor", "role"),
    [
        ("someone-else", "l1_investigator"),
        (OWNER, "l2_senior_investigator"),
        (OWNER, "mlro"),
    ],
)
def test_only_the_assigned_l1_owner_may_review(tmp_path, actor, role) -> None:
    setup = _Setup(tmp_path)

    with pytest.raises(ReviewError, match="assigned L1"):
        setup.decide("accept", actor=actor, role=role)


def test_review_requires_pending_review_and_an_imported_draft(tmp_path) -> None:
    setup = _Setup(tmp_path, submit=False)

    with pytest.raises(ReviewError, match="Pending review"):
        setup.decide("accept")

    setup.case_store.transition(
        case_id=setup.case.id,
        action=CaseAction.SUBMIT_DRAFT,
        role="l1_investigator",
        actor_id=OWNER,
    )
    assert setup.case_store.get(setup.case.id).state == CaseState.PENDING_REVIEW
    with pytest.raises(ReviewError, match="no draft under review"):
        setup.decide("accept")


def test_agent_draft_is_imported_once_and_history_is_append_only(tmp_path) -> None:
    setup = _Setup(tmp_path)
    setup.decide("accept")

    with pytest.raises(ReviewError, match="already has a draft"):
        setup.reviews.import_agent_draft(case_id=setup.case.id, run_id=RUN_ID, draft={})
    with sqlite3.connect(tmp_path / "reviews.sqlite") as connection:
        for statement in (
            "UPDATE draft_versions SET draft_json = '{}'",
            "DELETE FROM draft_versions",
            "UPDATE review_decisions SET reason = 'changed'",
            "DELETE FROM review_decisions",
        ):
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                connection.execute(statement)
