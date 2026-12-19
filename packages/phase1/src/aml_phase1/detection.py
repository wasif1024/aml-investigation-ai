from collections import defaultdict
from collections.abc import Iterable
from datetime import timedelta
from pathlib import Path

import yaml

from .models import Alert, Case, CaseEvidence, Dataset, Transaction


def validate_dataset(dataset: Dataset) -> None:
    if not isinstance(dataset, Dataset):
        raise TypeError("Detection requires an operational Dataset without evaluation labels")
    customer_ids = {customer.id for customer in dataset.customers}
    account_ids = {account.id for account in dataset.accounts}
    for account in dataset.accounts:
        if account.customer_id not in customer_ids:
            raise ValueError(f"Account {account.id} references unknown customer")
    seen_ids: set[str] = set()
    for tx in dataset.transactions:
        if tx.id in seen_ids:
            raise ValueError(f"Duplicate transaction ID: {tx.id}")
        seen_ids.add(tx.id)
        if tx.account_id not in account_ids:
            raise ValueError(f"Transaction {tx.id} references unknown account")
        if tx.amount_minor < 0:
            raise ValueError(f"Transaction {tx.id} has negative cents")
        if tx.direction not in {"deposit", "outflow"}:
            raise ValueError(f"Transaction {tx.id} has invalid direction")


def project_case_evidence(dataset: Dataset, case: Case, alerts: Iterable[Alert]) -> CaseEvidence:
    validate_dataset(dataset)
    if not isinstance(case, Case):
        raise TypeError("Case evidence projection requires a Case")
    if not case.id or not case.customer_id or not case.alert_ids:
        raise ValueError("Case evidence projection requires a case ID, customer, and alerts")
    if len(case.alert_ids) != len(set(case.alert_ids)):
        raise ValueError("Case contains duplicate alert IDs")

    customer_by_id = {customer.id: customer for customer in dataset.customers}
    account_by_id = {account.id: account for account in dataset.accounts}
    transaction_by_id = {transaction.id: transaction for transaction in dataset.transactions}
    if len(customer_by_id) != len(dataset.customers):
        raise ValueError("Dataset contains duplicate customer IDs")
    if len(account_by_id) != len(dataset.accounts):
        raise ValueError("Dataset contains duplicate account IDs")

    customer = customer_by_id.get(case.customer_id)
    if customer is None:
        raise ValueError("Case references an unknown customer")

    alerts_by_id: dict[str, Alert] = {}
    for alert in alerts:
        if not isinstance(alert, Alert):
            raise TypeError("Case evidence projection accepts Alert records only")
        if alert.id in alerts_by_id:
            raise ValueError("Alert input contains duplicate alert IDs")
        alerts_by_id[alert.id] = alert

    if any(alert_id not in alerts_by_id for alert_id in case.alert_ids):
        raise ValueError("Case references an unknown alert")
    case_alerts = tuple(alerts_by_id[alert_id] for alert_id in case.alert_ids)

    account_ids: set[str] = set()
    transaction_ids: set[str] = set()
    for alert in case_alerts:
        if alert.customer_id != case.customer_id:
            raise ValueError("Case contains an alert for a different customer")
        account = account_by_id.get(alert.account_id)
        if account is None or account.customer_id != case.customer_id:
            raise ValueError("Case alert references an account outside the case customer")
        if not alert.evidence_ids or len(alert.evidence_ids) != len(set(alert.evidence_ids)):
            raise ValueError("Case alert must contain unique evidence transaction IDs")

        account_ids.add(alert.account_id)
        for transaction_id in alert.evidence_ids:
            transaction = transaction_by_id.get(transaction_id)
            if (
                transaction is None
                or transaction.account_id != alert.account_id
                or transaction.customer_id != case.customer_id
            ):
                raise ValueError("Case alert references evidence outside its account")
            transaction_ids.add(transaction_id)

    return CaseEvidence(
        case_id=case.id,
        state=case.state,
        customer=customer,
        accounts=tuple(account_by_id[account_id] for account_id in sorted(account_ids)),
        alerts=case_alerts,
        transactions=tuple(
            transaction for transaction in dataset.transactions if transaction.id in transaction_ids
        ),
    )


def load_rules(path: str | Path) -> tuple[dict, ...]:
    with Path(path).open("r", encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    rules = document.get("rules", [])
    if not isinstance(rules, list):
        raise TypeError("Detection rules must be a list")
    return tuple(rules)


def approved_rules(rules: Iterable[dict]) -> tuple[dict, ...]:
    approved = tuple(rule for rule in rules if rule.get("status") == "approved")
    if not approved:
        raise ValueError("No approved detection rules")
    return approved


class DetectionEngine:
    def __init__(self, rules: Iterable[dict], require_approved: bool = True):
        supplied = tuple(rules)
        self.rules = approved_rules(supplied) if require_approved else supplied
        self.rules_by_id = {rule["id"]: rule for rule in self.rules}

    def detect(self, dataset: Dataset) -> tuple[Alert, ...]:
        validate_dataset(dataset)
        alerts: list[Alert] = []
        for rule in self.rules:
            rule_id = rule["id"]
            detector = getattr(self, f"_detect_{rule_id.lower()}", None)
            if detector:
                alerts.extend(detector(dataset, rule))
        alerts.sort(key=lambda alert: (alert.detected_at, alert.customer_id, alert.rule_id))
        return tuple(alerts)

    def group_into_cases(self, alerts: Iterable[Alert]) -> tuple[Case, ...]:
        grouped: dict[str, list[Alert]] = defaultdict(list)
        for alert in alerts:
            grouped[alert.customer_id].append(alert)
        return tuple(
            Case(
                id=f"CASE-{index:04d}",
                customer_id=customer_id,
                state="New",
                alert_ids=[alert.id for alert in customer_alerts],
            )
            for index, (customer_id, customer_alerts) in enumerate(sorted(grouped.items()), start=1)
        )

    def _base_alert(
        self,
        rule: dict,
        dataset: Dataset,
        account_id: str,
        evidence: Iterable[Transaction],
    ) -> Alert:
        evidence_tuple = tuple(tx.id for tx in evidence)
        account = next(account for account in dataset.accounts if account.id == account_id)
        detected_at = max((tx.timestamp for tx in evidence), default=None)
        if detected_at is None:
            raise ValueError("Detection evidence cannot be empty")
        return Alert(
            id=f"ALERT-{rule['id']}-{evidence_tuple[0]}",
            customer_id=account.customer_id,
            account_id=account_id,
            rule_id=rule["id"],
            rule_version=rule["version"],
            detected_at=detected_at,
            evidence_ids=evidence_tuple,
        )

    def _detect_r1(self, dataset: Dataset, rule: dict) -> list[Alert]:
        params = rule["params"]
        alerts = []
        by_account: dict[str, list[Transaction]] = defaultdict(list)
        for tx in dataset.transactions:
            if tx.direction == "deposit":
                by_account[tx.account_id].append(tx)
        window = timedelta(days=params["window_days"])
        threshold = params["reporting_threshold_minor"]
        band_min = threshold * params["band_min_pct"] // 100
        band_max = threshold * params["band_max_pct"] // 100
        for account_id, transactions in by_account.items():
            for index, tx in enumerate(transactions):
                window_tx = [
                    item for item in transactions[index:] if item.timestamp - tx.timestamp <= window
                ]
                total = sum(item.amount_minor for item in window_tx)
                if len(window_tx) >= params["min_deposits"] and band_min <= total <= band_max:
                    alerts.append(self._base_alert(rule, dataset, account_id, window_tx))
                    break
        return alerts

    def _detect_r2(self, dataset: Dataset, rule: dict) -> list[Alert]:
        params = rule["params"]
        alerts = []
        by_account: dict[str, list[Transaction]] = defaultdict(list)
        for tx in dataset.transactions:
            by_account[tx.account_id].append(tx)
        window = timedelta(hours=params["window_hours"])
        for account_id, transactions in by_account.items():
            inflows = [tx for tx in transactions if tx.direction == "deposit"]
            outflows = [tx for tx in transactions if tx.direction == "outflow"]
            for inflow in inflows:
                outflow_window = [
                    tx
                    for tx in outflows
                    if timedelta(0) <= tx.timestamp - inflow.timestamp <= window
                ]
                if inflow.amount_minor < params["min_inflow_minor"] or not outflow_window:
                    continue
                outflow_total = sum(tx.amount_minor for tx in outflow_window)
                percentage = outflow_total * 100 // inflow.amount_minor
                if percentage >= params["min_outflow_pct"]:
                    evidence = (inflow, *outflow_window)
                    alerts.append(self._base_alert(rule, dataset, account_id, evidence))
                    break
        return alerts

    def _detect_r3(self, dataset: Dataset, rule: dict) -> list[Alert]:
        params = rule["params"]
        jurisdictions = set(params["jurisdictions"])
        if not jurisdictions:
            jurisdictions = {"XR1"}
        alerts = []
        by_account: dict[str, list[Transaction]] = defaultdict(list)
        for tx in dataset.transactions:
            by_account[tx.account_id].append(tx)
        window = timedelta(days=params["window_days"])
        for account_id, transactions in by_account.items():
            for index, tx in enumerate(transactions):
                window_tx = [
                    item
                    for item in transactions[index:]
                    if item.counterparty_jurisdiction in jurisdictions
                    and timedelta(0) <= item.timestamp - tx.timestamp <= window
                ]
                if sum(item.amount_minor for item in window_tx) >= params["min_total_minor"]:
                    alerts.append(self._base_alert(rule, dataset, account_id, window_tx))
                    break
        return alerts

    def _detect_r4(self, dataset: Dataset, rule: dict) -> list[Alert]:
        params = rule["params"]
        alerts = []
        by_account: dict[str, list[Transaction]] = defaultdict(list)
        for tx in dataset.transactions:
            by_account[tx.account_id].append(tx)
        dormant_days = params["dormant_months"] * 30
        movement_window = timedelta(days=params["window_days"])
        for account_id, transactions in by_account.items():
            outflows = [tx for tx in transactions if tx.direction == "outflow"]
            for first_movement in outflows:
                prior = [tx for tx in transactions if tx.timestamp < first_movement.timestamp]
                if not prior:
                    continue
                last_activity = max(tx.timestamp for tx in prior)
                if (first_movement.timestamp - last_activity).days < dormant_days:
                    continue
                movement = [
                    tx
                    for tx in outflows
                    if timedelta(0) <= tx.timestamp - first_movement.timestamp <= movement_window
                ]
                if sum(tx.amount_minor for tx in movement) >= params["min_moved_minor"]:
                    evidence = (
                        max(
                            (tx for tx in prior if tx.timestamp == last_activity),
                            key=lambda tx: tx.id,
                        ),
                        *movement,
                    )
                    alerts.append(self._base_alert(rule, dataset, account_id, evidence))
                    break
        return alerts

    def _detect_r5(self, dataset: Dataset, rule: dict) -> list[Alert]:
        params = rule["params"]
        alerts = []
        by_account: dict[str, list[Transaction]] = defaultdict(list)
        for tx in dataset.transactions:
            by_account[tx.account_id].append(tx)
        window = timedelta(days=params["window_days"])
        for account_id, transactions in by_account.items():
            deposits = [tx for tx in transactions if tx.direction == "deposit"]
            for index, tx in enumerate(deposits):
                inbound = [
                    item for item in deposits[index:] if item.timestamp - tx.timestamp <= window
                ]
                sender_ids = {item.counterparty_id for item in inbound}
                if len(sender_ids) < params["min_distinct_senders"]:
                    continue
                outflows = [
                    item
                    for item in transactions
                    if item.direction == "outflow"
                    and item.timestamp >= tx.timestamp
                    and item.timestamp <= tx.timestamp + window
                ]
                if (
                    len({item.counterparty_id for item in outflows})
                    <= params["max_outflow_counterparties"]
                ):
                    evidence = tuple(inbound) + tuple(outflows)
                    if outflows:
                        alerts.append(self._base_alert(rule, dataset, account_id, evidence))
                        break
        return alerts
