from collections.abc import Callable, Iterable, Mapping
from datetime import date
from typing import Any

from aml_contracts.privacy import PiiProtector
from aml_phase1 import Alert, Case, CaseEvidence, Dataset, project_case_evidence, validate_dataset

from .gateway import ToolContext

_PAGE_SIZE = 200


class SyntheticDatasetToolBackend:
    """Read-only MCP backend over case-scoped projections of synthetic data."""

    def __init__(
        self,
        dataset: Dataset,
        cases: Iterable[Case],
        alerts: Iterable[Alert],
        rules: Iterable[Mapping[str, Any]],
        pii_for_run: Callable[[str], PiiProtector],
    ) -> None:
        validate_dataset(dataset)
        alert_records = tuple(alerts)
        self._pii_for_run = pii_for_run
        self._evidence_by_case: dict[str, CaseEvidence] = {}
        for case in cases:
            if case.id in self._evidence_by_case:
                raise ValueError(f"Duplicate case ID: {case.id}")
            self._evidence_by_case[case.id] = project_case_evidence(dataset, case, alert_records)

        self._rules_by_id: dict[str, dict[str, Any]] = {}
        for rule in rules:
            rule_id = rule.get("id")
            if not isinstance(rule_id, str) or not rule_id:
                raise ValueError("Rule definitions must have a non-empty ID")
            if rule_id in self._rules_by_id:
                raise ValueError(f"Duplicate rule ID: {rule_id}")
            self._rules_by_id[rule_id] = dict(rule)

        for evidence in self._evidence_by_case.values():
            for alert in evidence.alerts:
                rule = self._rules_by_id.get(alert.rule_id)
                if rule is None or rule.get("version") != alert.rule_version:
                    raise ValueError(
                        f"Case alert {alert.id} has no matching rule definition and version"
                    )

    async def execute(
        self, tool_name: str, context: ToolContext, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        evidence = self._evidence_by_case.get(context.case_id)
        if evidence is None:
            raise LookupError("No synthetic evidence exists for the authenticated case")

        if tool_name == "get_case":
            return evidence.to_backend_payload()
        if tool_name == "get_transactions":
            return self._get_transactions(evidence, context, arguments)
        if tool_name == "explain_rule_hit":
            return self._explain_rule_hit(evidence, arguments)
        raise NotImplementedError(f"Synthetic backend does not implement {tool_name!r}")

    async def customer_belongs_to_case(
        self, case_id: str, customer_token: str, run_id: str
    ) -> bool:
        evidence = self._evidence_by_case.get(case_id)
        if evidence is None:
            return False
        expected_token = self._pii_for_run(run_id).token(evidence.customer.id, "CUSTOMER")
        return customer_token == expected_token

    async def alert_belongs_to_case(self, case_id: str, alert_id: str) -> bool:
        evidence = self._evidence_by_case.get(case_id)
        return evidence is not None and any(alert.id == alert_id for alert in evidence.alerts)

    def _get_transactions(
        self,
        evidence: CaseEvidence,
        context: ToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        customer_token = arguments.get("customer_id")
        if not isinstance(customer_token, str):
            raise TypeError("A run-scoped customer token is required")
        expected_token = self._pii_for_run(context.run_id).token(evidence.customer.id, "CUSTOMER")
        if customer_token != expected_token:
            raise PermissionError("Requested customer is outside the authenticated case")

        start_date = date.fromisoformat(str(arguments["start_date"]))
        end_date = date.fromisoformat(str(arguments["end_date"]))
        if end_date < start_date or (end_date - start_date).days > 180:
            raise ValueError("Transaction window is invalid")
        page = arguments.get("page", 1)
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            raise ValueError("Transaction page must be a positive integer")

        payload_by_id = {
            transaction["transaction_id"]: transaction
            for transaction in evidence.to_backend_payload()["transactions"]
        }
        matching = [
            payload_by_id[transaction.id]
            for transaction in evidence.transactions
            if start_date <= transaction.timestamp.date() <= end_date
        ]
        offset = (page - 1) * _PAGE_SIZE
        return {
            "transactions": matching[offset : offset + _PAGE_SIZE],
            "page": page,
            "page_size": _PAGE_SIZE,
            "total": len(matching),
        }

    def _explain_rule_hit(
        self, evidence: CaseEvidence, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        alert_id = arguments.get("alert_id")
        alert = next((item for item in evidence.alerts if item.id == alert_id), None)
        if alert is None:
            raise PermissionError("Requested alert is outside the authenticated case")

        payload = evidence.to_backend_payload()
        alert_payload = next(item for item in payload["alerts"] if item["alert_id"] == alert.id)
        evidence_ids = set(alert.evidence_ids)
        cited_transactions = [
            item for item in payload["transactions"] if item["transaction_id"] in evidence_ids
        ]
        rule = self._rules_by_id[alert.rule_id]
        return {
            "alert": alert_payload,
            "rule": {
                "rule_id": alert.rule_id,
                "typology": rule.get("typology"),
                "version": alert.rule_version,
                "status": rule.get("status"),
                "parameters": rule.get("params", {}),
            },
            "evidence": cited_transactions,
        }
