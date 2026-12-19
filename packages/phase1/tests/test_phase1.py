from dataclasses import replace
from typing import cast

import pytest
from aml_phase1 import (
    AuditEntry,
    HashChainedAuditLog,
    generate_dataset,
    load_rules,
    project_case_evidence,
)
from aml_phase1.dataset import generate_evaluation_fixture
from aml_phase1.detection import DetectionEngine, approved_rules, validate_dataset
from aml_phase1.models import Dataset


def _approved_rules():
    rules = load_rules("config/detection-rules.yaml")
    return tuple({**rule, "status": "approved"} for rule in rules)


def test_dataset_is_deterministic_and_covers_15_months():
    first = generate_dataset(2026)
    second = generate_dataset(2026)

    assert first == second
    assert len(first.transactions) > 100
    assert min(tx.timestamp for tx in first.transactions).year == 2025
    assert max(tx.timestamp for tx in first.transactions).year == 2026


def test_operational_dataset_excludes_labels_and_rejects_evaluation_fixture():
    dataset = generate_dataset(2026)
    fixture = generate_evaluation_fixture(2026)

    assert dataset == fixture.dataset
    assert fixture == generate_evaluation_fixture(2026)
    assert not hasattr(dataset, "ground_truth")
    with pytest.raises(TypeError, match="operational Dataset"):
        DetectionEngine(_approved_rules()).detect(cast(Dataset, fixture))


def test_ingestion_rejects_unknown_accounts_and_negative_cents():
    dataset = generate_dataset(2026)
    bad_tx = replace(dataset.transactions[0], account_id="missing")
    bad_dataset = replace(dataset, transactions=(bad_tx,))
    with pytest.raises(ValueError, match="unknown account"):
        validate_dataset(bad_dataset)

    bad_tx = replace(dataset.transactions[0], amount_minor=-1)
    bad_dataset = replace(dataset, transactions=(bad_tx,))
    with pytest.raises(ValueError, match="negative cents"):
        validate_dataset(bad_dataset)


def test_only_approved_rules_run():
    with pytest.raises(ValueError, match="No approved"):
        approved_rules(load_rules("config/detection-rules.yaml"))

    engine = DetectionEngine(_approved_rules())
    alerts = engine.detect(generate_dataset(2026))
    assert {alert.rule_id for alert in alerts} == {"R1", "R2", "R3", "R4", "R5"}


def test_every_planted_typology_is_flagged_but_near_misses_are_not():
    dataset = generate_dataset(2026)
    alerts = DetectionEngine(_approved_rules()).detect(dataset)

    alert_customers = {alert.customer_id for alert in alerts}
    assert {"C001", "C002", "C003", "C004", "C005"} <= alert_customers
    assert not {"C006", "C007", "C008", "C009", "C010"} & alert_customers


def test_alerts_group_by_customer_into_new_cases():
    dataset = generate_dataset(2026)
    engine = DetectionEngine(_approved_rules())
    alerts = engine.detect(dataset)
    cases = engine.group_into_cases(alerts)

    assert len(cases) == len({alert.customer_id for alert in alerts})
    assert all(case.state == "New" for case in cases)
    assert all(case.alert_ids for case in cases)


def test_case_projection_contains_only_linked_case_evidence():
    dataset = generate_dataset(2026)
    engine = DetectionEngine(_approved_rules())
    alerts = engine.detect(dataset)
    case = engine.group_into_cases(alerts)[0]

    evidence = project_case_evidence(dataset, case, alerts)
    expected_ids = {
        transaction_id
        for alert in alerts
        if alert.id in case.alert_ids
        for transaction_id in alert.evidence_ids
    }

    assert evidence.case_id == case.id
    assert evidence.customer.id == case.customer_id
    assert {alert.id for alert in evidence.alerts} == set(case.alert_ids)
    assert {transaction.id for transaction in evidence.transactions} == expected_ids
    assert all(transaction.customer_id == case.customer_id for transaction in evidence.transactions)
    assert len(evidence.transactions) < len(dataset.transactions)
    assert not hasattr(evidence, "ground_truth")


def test_case_projection_rejects_missing_alert_and_cross_case_evidence():
    dataset = generate_dataset(2026)
    engine = DetectionEngine(_approved_rules())
    alerts = engine.detect(dataset)
    case = engine.group_into_cases(alerts)[0]
    cross_case_transaction = next(
        transaction
        for transaction in dataset.transactions
        if transaction.customer_id != case.customer_id
    )

    with pytest.raises(ValueError, match="unknown alert"):
        project_case_evidence(
            dataset, replace(case, alert_ids=[*case.alert_ids, "missing"]), alerts
        )

    altered_alerts = tuple(
        replace(alert, evidence_ids=(cross_case_transaction.id,))
        if alert.id in case.alert_ids
        else alert
        for alert in alerts
    )
    with pytest.raises(ValueError, match="evidence outside"):
        project_case_evidence(dataset, case, altered_alerts)


def test_hash_chain_is_valid_and_detects_tampering():
    audit = HashChainedAuditLog()
    first = audit.append("rule.approved", {"rule_id": "R1", "version": 1})
    second = audit.append("alert.created", {"alert_id": "ALERT-R1-A001"})

    assert isinstance(first, AuditEntry)
    assert second.previous_hash == first.hash
    assert audit.verify()

    entries = list(audit.entries)
    tampered = replace(entries[0], payload={"rule_id": "R2", "version": 1})
    audit._entries[0] = tampered
    assert not audit.verify()
