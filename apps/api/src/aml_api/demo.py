"""Load the seeded synthetic dataset's cases into a case store for the queue demo.

The demo uses the project's draft detection rules, as the M1 evaluation does; production
detection runs only governance-approved rule versions (DET-05). Ground-truth labels are
never read here.
"""

from pathlib import Path

from aml_case import SQLiteCaseStore
from aml_phase1 import DetectionEngine, generate_dataset, load_rules


def load_demo_cases(
    store: SQLiteCaseStore,
    *,
    seed: int = 2026,
    rules_path: str | Path = "config/detection-rules.yaml",
) -> int:
    """Create one ``New`` case per grouped alert set; return the number of cases."""
    rules = load_rules(str(rules_path))
    typology_by_rule = {rule["id"]: rule["typology"] for rule in rules}
    engine = DetectionEngine(rules, require_approved=False)
    alerts = engine.detect(generate_dataset(seed))
    alerts_by_id = {alert.id: alert for alert in alerts}
    cases = engine.group_into_cases(alerts)
    for case in cases:
        case_alerts = [alerts_by_id[alert_id] for alert_id in case.alert_ids]
        store.create(
            case_id=case.id,
            customer_id=case.customer_id,
            alert_ids=tuple(case.alert_ids),
            typologies=tuple(typology_by_rule[alert.rule_id] for alert in case_alerts),
            opened_at=min(alert.detected_at for alert in case_alerts).isoformat(),
        )
    return len(cases)
