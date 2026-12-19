import argparse
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .dataset import generate_evaluation_fixture
from .detection import DetectionEngine, load_rules
from .models import Alert, Dataset, EvaluationFixture, GroundTruth

type CaseKey = tuple[str, str, str]


@dataclass(frozen=True)
class M1EvaluationReport:
    seed: int
    planted_count: int
    detected_count: int
    alert_count: int
    near_miss_count: int
    missed_positives: tuple[str, ...]
    false_positive_alerts: tuple[str, ...]
    flagged_near_misses: tuple[str, ...]
    precision: float
    recall: float

    @property
    def passed(self) -> bool:
        return (
            self.precision == 1.0
            and self.recall == 1.0
            and not self.false_positive_alerts
            and not self.missed_positives
            and not self.flagged_near_misses
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "seed": self.seed,
            "thresholds": {
                "precision": 1.0,
                "recall": 1.0,
                "flagged_near_misses": 0,
            },
            "metrics": {
                "planted": self.planted_count,
                "detected": self.detected_count,
                "alerts": self.alert_count,
                "near_misses": self.near_miss_count,
                "precision": self.precision,
                "recall": self.recall,
            },
            "missed_positives": list(self.missed_positives),
            "false_positive_alerts": list(self.false_positive_alerts),
            "flagged_near_misses": list(self.flagged_near_misses),
            "passed": self.passed,
        }


def _case_key(typology: str, customer_id: str, account_id: str) -> CaseKey:
    return typology, customer_id, account_id


def _case_label(key: CaseKey) -> str:
    return ":".join(key)


def _validate_ground_truth(
    dataset: Dataset, ground_truth: tuple[GroundTruth, ...], known_typologies: set[str]
) -> tuple[dict[CaseKey, GroundTruth], dict[CaseKey, GroundTruth]]:
    if not known_typologies:
        raise ValueError("M1 evaluation requires configured rule typologies")

    customer_by_account = {account.id: account.customer_id for account in dataset.accounts}
    transactions_by_id = {transaction.id: transaction for transaction in dataset.transactions}
    positives: dict[CaseKey, GroundTruth] = {}
    near_misses: dict[CaseKey, GroundTruth] = {}
    all_keys: set[CaseKey] = set()

    for truth in ground_truth:
        if truth.typology not in known_typologies:
            raise ValueError(f"Ground truth uses unknown typology: {truth.typology}")
        if customer_by_account.get(truth.account_id) != truth.customer_id:
            raise ValueError(
                f"Ground truth account/customer mismatch: "
                f"{truth.typology}:{truth.customer_id}:{truth.account_id}"
            )
        if not truth.transaction_ids:
            raise ValueError(f"Ground truth has no transaction evidence: {truth.typology}")

        for transaction_id in truth.transaction_ids:
            transaction = transactions_by_id.get(transaction_id)
            if (
                transaction is None
                or transaction.account_id != truth.account_id
                or transaction.customer_id != truth.customer_id
            ):
                raise ValueError(
                    f"Ground truth transaction does not belong to its account/customer: "
                    f"{transaction_id}"
                )

        key = _case_key(truth.typology, truth.customer_id, truth.account_id)
        if key in all_keys:
            raise ValueError(f"Duplicate ground-truth case: {_case_label(key)}")
        all_keys.add(key)
        (near_misses if truth.near_miss else positives)[key] = truth

    if not positives or not near_misses:
        raise ValueError("M1 evaluation requires planted positives and near-miss negatives")
    return positives, near_misses


def evaluate_m1(
    fixture: EvaluationFixture,
    alerts: Iterable[Alert],
    rules: Iterable[Mapping[str, object]],
) -> M1EvaluationReport:
    if not isinstance(fixture, EvaluationFixture):
        raise TypeError("M1 evaluation requires an EvaluationFixture")
    dataset = fixture.dataset
    rule_typologies: dict[str, str] = {}
    for rule in rules:
        rule_id = rule.get("id")
        typology = rule.get("typology")
        if not isinstance(rule_id, str) or not isinstance(typology, str):
            raise TypeError("Evaluation rules must define string ids and typologies")
        if rule_id in rule_typologies:
            raise ValueError(f"Duplicate evaluation rule id: {rule_id}")
        rule_typologies[rule_id] = typology

    positives, near_misses = _validate_ground_truth(
        dataset, fixture.ground_truth, set(rule_typologies.values())
    )
    alert_results = tuple(alerts)
    matched_positives: set[CaseKey] = set()
    matched_alerts = 0
    false_positives: list[str] = []
    flagged_near_misses: set[CaseKey] = set()

    for alert in alert_results:
        typology = rule_typologies.get(alert.rule_id)
        if typology is None:
            false_positives.append(
                f"unknown-rule({alert.rule_id}):{alert.customer_id}:{alert.account_id}"
            )
            continue

        key = _case_key(typology, alert.customer_id, alert.account_id)
        if key in near_misses:
            flagged_near_misses.add(key)

        truth = positives.get(key)
        if (
            truth is not None
            and key not in matched_positives
            and set(truth.transaction_ids) <= set(alert.evidence_ids)
        ):
            matched_positives.add(key)
            matched_alerts += 1
        else:
            false_positives.append(f"{alert.rule_id}:{alert.customer_id}:{alert.account_id}")

    missed = tuple(sorted(set(positives) - matched_positives))
    flagged_near_miss_labels = tuple(sorted(_case_label(key) for key in flagged_near_misses))
    false_positive_labels = tuple(sorted(false_positives))
    precision = matched_alerts / len(alert_results) if alert_results else 0.0
    recall = len(matched_positives) / len(positives)

    return M1EvaluationReport(
        seed=dataset.seed,
        planted_count=len(positives),
        detected_count=len(matched_positives),
        alert_count=len(alert_results),
        near_miss_count=len(near_misses),
        missed_positives=tuple(_case_label(key) for key in missed),
        false_positive_alerts=false_positive_labels,
        flagged_near_misses=flagged_near_miss_labels,
        precision=precision,
        recall=recall,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the synthetic Phase 1 M1 evaluation.")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--rules", type=Path, default=Path("config/detection-rules.yaml"))
    args = parser.parse_args()

    fixture = generate_evaluation_fixture(args.seed)
    rules = load_rules(args.rules)
    # Draft rules can be evaluated on synthetic data without changing their approval status.
    alerts = DetectionEngine(rules, require_approved=False).detect(fixture.dataset)
    report = evaluate_m1(fixture, alerts, rules)
    print(json.dumps(report.as_dict(), indent=2, sort_keys=True))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
