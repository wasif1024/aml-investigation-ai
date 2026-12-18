from dataclasses import replace

from aml_phase1 import DetectionEngine, generate_dataset, load_rules
from aml_phase1.evaluation import evaluate_m1


def _evaluation_inputs():
    dataset = generate_dataset(2026)
    rules = load_rules("config/detection-rules.yaml")
    alerts = DetectionEngine(rules, require_approved=False).detect(dataset)
    return dataset, rules, alerts


def test_m1_evaluation_meets_typology_precision_and_recall_thresholds():
    dataset, rules, alerts = _evaluation_inputs()

    report = evaluate_m1(dataset, alerts, rules)

    assert report.passed
    assert report.planted_count == 5
    assert report.detected_count == 5
    assert report.near_miss_count == 5
    assert report.alert_count == 5
    assert report.precision == 1.0
    assert report.recall == 1.0
    assert report.flagged_near_misses == ()
    assert report.false_positive_alerts == ()


def test_m1_evaluation_fails_for_a_missed_typology_and_a_flagged_near_miss():
    dataset, rules, alerts = _evaluation_inputs()
    near_miss = next(
        truth
        for truth in dataset.ground_truth
        if truth.near_miss and truth.typology == "structuring"
    )
    false_positive = replace(
        alerts[0],
        id="ALERT-R1-A006",
        customer_id=near_miss.customer_id,
        account_id=near_miss.account_id,
        evidence_ids=near_miss.transaction_ids,
    )
    results = tuple(alert for alert in alerts if alert.rule_id != "R4") + (false_positive,)

    report = evaluate_m1(dataset, results, rules)

    assert not report.passed
    assert report.recall == 0.8
    assert report.precision == 0.8
    assert report.missed_positives == ("dormant_reactivation:C004:A004",)
    assert report.false_positive_alerts == ("R1:C006:A006",)
    assert report.flagged_near_misses == ("structuring:C006:A006",)
