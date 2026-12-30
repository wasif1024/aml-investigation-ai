from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from types import MappingProxyType
from typing import Any

from aml_contracts.privacy import PiiProtector, PrivacyViolation
from aml_phase1 import (
    Alert,
    Case,
    CaseEvidence,
    Dataset,
    Transaction,
    project_case_evidence,
    validate_dataset,
)
from pydantic import ValidationError

from .drafts import PendingDraftStore
from .gateway import (
    AlertRuleClaim,
    Claim,
    DraftConfidence,
    DraftLimitation,
    DraftRecommendation,
    InvestigationDraft,
    ToolContext,
    ToolDenied,
    TransactionAmountClaim,
    TransactionDateClaim,
    TransactionDirectionClaim,
)

_PAGE_SIZE = 200
_RECOMMENDATION_TEXT: dict[DraftRecommendation, str] = {
    "close": "Close as a false positive.",
    "escalate": "Escalate for four-eyes approval.",
    "request_information": "Request more information before a decision.",
}

_CONFIDENCE_TEXT: dict[DraftConfidence, str] = {
    "low": "Low.",
    "medium": "Medium.",
    "high": "High.",
}

_LIMITATION_TEXT: dict[DraftLimitation, str] = {
    "case_scoped_evidence": "This draft uses only evidence linked to the current case.",
    "alert_linked_activity_only": (
        "Activity metrics include only transactions linked to alerts in this case."
    ),
    "synthetic_prior_case_metadata": (
        "Prior-case results are synthetic metadata without historical transaction details."
    ),
    "direct_counterparties_only": "Network evidence includes direct counterparties only.",
    "no_expected_activity_baseline": "No independent expected-activity baseline is available.",
}


@dataclass(frozen=True)
class _SyntheticPriorCase:
    case_id: str
    customer_id: str
    closed_at: date


class SyntheticDatasetToolBackend:
    """Local synthetic MCP backend with case-scoped reads and optional pending drafts."""

    def __init__(
        self,
        dataset: Dataset,
        cases: Iterable[Case],
        alerts: Iterable[Alert],
        rules: Iterable[Mapping[str, Any]],
        pii_for_run: Callable[[str], PiiProtector],
        draft_store: PendingDraftStore | None = None,
    ) -> None:
        validate_dataset(dataset)
        alert_records = tuple(alerts)
        self._pii_for_run = pii_for_run
        self._draft_store = draft_store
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

        self._prior_cases_by_customer = self._seed_prior_cases()
        # Every raw name and ID in the dataset, not just this case's, so a memo naming
        # another customer or account is still redacted (NFR-09). Categories match the
        # field tokens, so a name in a memo gets the same token as the name field.
        known: dict[str, str] = {}
        for customer in dataset.customers:
            known[customer.name] = "PERSON"
            known[customer.id] = "CUSTOMER"
        for account in dataset.accounts:
            known[account.id] = "ACCOUNT"
        for transaction in dataset.transactions:
            known[transaction.counterparty_id] = "COUNTERPARTY"
        self._known_identifiers = MappingProxyType(known)

    def known_identifiers(self) -> Mapping[str, str]:
        return self._known_identifiers

    def evidence_payload(self, case_id: str) -> dict[str, Any]:
        """Raw case evidence (alerts, accounts, transactions) for an AUD-02 package.

        Not sanitized: the package builder tokenizes the whole package once.
        """
        evidence = self._evidence_by_case.get(case_id)
        if evidence is None:
            raise LookupError(f"No synthetic evidence exists for case {case_id}")
        return evidence.to_backend_payload()

    async def execute(
        self, tool_name: str, context: ToolContext, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        evidence = self._evidence_by_case.get(context.case_id)
        if evidence is None:
            raise LookupError("No synthetic evidence exists for the authenticated case")

        if tool_name in {
            "get_transactions",
            "get_customer_profile",
            "get_counterparty_graph",
            "search_prior_cases",
        }:
            self._validate_customer_token(evidence, context, arguments)

        if tool_name == "get_case":
            return evidence.to_backend_payload()
        if tool_name == "get_transactions":
            return self._get_transactions(evidence, arguments)
        if tool_name == "explain_rule_hit":
            return self._explain_rule_hit(evidence, arguments)
        if tool_name == "get_customer_profile":
            return self._get_customer_profile(evidence)
        if tool_name == "get_counterparty_graph":
            return self._get_counterparty_graph(evidence, arguments)
        if tool_name == "search_prior_cases":
            return self._search_prior_cases(evidence)
        if tool_name == "submit_draft":
            return self._submit_draft(evidence, context, arguments)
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
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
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

    def _get_customer_profile(self, evidence: CaseEvidence) -> Mapping[str, Any]:
        transactions = evidence.transactions
        deposits = [item for item in transactions if item.direction == "deposit"]
        outflows = [item for item in transactions if item.direction == "outflow"]
        return {
            "customer_id": evidence.customer.id,
            "jurisdiction": evidence.customer.jurisdiction,
            "account_count": len(evidence.accounts),
            "alert_count": len(evidence.alerts),
            "transaction_summary": {
                "transaction_count": len(transactions),
                "deposit_count": len(deposits),
                "outflow_count": len(outflows),
                "deposit_amount_minor": sum(item.amount_minor for item in deposits),
                "outflow_amount_minor": sum(item.amount_minor for item in outflows),
                "evidence_ids": [item.id for item in transactions],
            },
            "activity_period": {
                "start": min(item.timestamp for item in transactions).isoformat()
                if transactions
                else None,
                "end": max(item.timestamp for item in transactions).isoformat()
                if transactions
                else None,
            },
            "limitations": [
                "Profile metrics include only transactions linked to alerts in this case."
            ],
        }

    def _get_counterparty_graph(
        self, evidence: CaseEvidence, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        depth = arguments["depth"]
        counterparties: dict[str, list[Transaction]] = {}
        for transaction in evidence.transactions:
            counterparties.setdefault(transaction.counterparty_id, []).append(transaction)

        results = []
        for counterparty_id, transactions in sorted(counterparties.items()):
            deposits = [item for item in transactions if item.direction == "deposit"]
            outflows = [item for item in transactions if item.direction == "outflow"]
            results.append(
                {
                    "counterparty_id": counterparty_id,
                    "transaction_count": len(transactions),
                    "inflow_amount_minor": sum(item.amount_minor for item in deposits),
                    "outflow_amount_minor": sum(item.amount_minor for item in outflows),
                    "evidence_ids": [item.id for item in transactions],
                }
            )

        return {
            "customer_id": evidence.customer.id,
            "requested_depth": depth,
            "returned_depth": 1 if results else 0,
            "counterparties": results,
            "limitations": [
                "Only direct counterparties are available from case-linked transactions."
            ],
        }

    def _search_prior_cases(self, evidence: CaseEvidence) -> Mapping[str, Any]:
        prior_cases = self._prior_cases_by_customer.get(evidence.customer.id, ())
        return {
            "customer_id": evidence.customer.id,
            "cases": [
                {
                    "prior_case_id": prior_case.case_id,
                    "customer_id": prior_case.customer_id,
                    "closed_at": prior_case.closed_at.isoformat(),
                    "state": "Closed",
                    "source": "synthetic_demo_seed",
                    "evidence_ids": [prior_case.case_id],
                }
                for prior_case in prior_cases
            ],
            "total": len(prior_cases),
            "limitations": [
                "Prior cases are synthetic demonstration metadata without historical transaction details."
            ],
        }

    def render_draft(
        self, *, case_id: str, run_id: str, draft: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Validate a typed draft against the case's evidence and render it, sanitized.

        The one check for every draft version: the agent's ``submit_draft`` and every L1
        edit (HIT-01) pass through here. Raises ``ToolDenied`` if any check fails.
        """
        evidence = self._evidence_by_case.get(case_id)
        if evidence is None:
            raise ToolDenied("No synthetic evidence exists for this case")
        try:
            typed_draft = InvestigationDraft.model_validate(draft)
        except ValidationError as error:
            raise ToolDenied("Draft failed schema validation") from error
        rendered_claims = self._validate_and_render_claims(evidence, typed_draft.claims)
        limitations = [_LIMITATION_TEXT[code] for code in typed_draft.limitations]
        rendered_draft = {
            "summary": "\n".join(claim["statement"] for claim in rendered_claims),
            "claims": rendered_claims,
            "recommendation": typed_draft.recommendation,
            "confidence": typed_draft.confidence,
            "limitations": limitations,
            # Fixed text that closes the draft, so it always ends with all three (AGT-05).
            "conclusion": "\n".join(
                [
                    f"Recommendation: {_RECOMMENDATION_TEXT[typed_draft.recommendation]}",
                    f"Confidence: {_CONFIDENCE_TEXT[typed_draft.confidence]}",
                    "Limitations:",
                    *(f"- {text}" for text in limitations),
                ]
            ),
        }

        protector = self._pii_for_run(run_id).with_known_values(self._known_identifiers)
        safe_draft = protector.sanitize_payload(rendered_draft)
        if not isinstance(safe_draft, dict):
            raise TypeError("Sanitized draft must be a JSON object")
        try:
            protector.assert_clean(safe_draft)
        except PrivacyViolation as error:
            raise ToolDenied("Draft contains unredacted personal data") from error
        return safe_draft

    def _submit_draft(
        self,
        evidence: CaseEvidence,
        context: ToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if self._draft_store is None:
            raise RuntimeError("A persistent pending-draft store must be configured")
        if arguments.get("case_id") != context.case_id:
            raise ToolDenied("Requested case is outside this agent run")

        safe_draft = self.render_draft(
            case_id=evidence.case_id, run_id=context.run_id, draft=arguments["draft"]
        )
        record = self._draft_store.save_pending(context.run_id, context.case_id, safe_draft)
        return {
            "case_id": record.case_id,
            "status": record.status,
            "submitted_at": record.submitted_at,
        }

    def _validate_and_render_claims(
        self, evidence: CaseEvidence, claims: list[Claim]
    ) -> list[dict[str, Any]]:
        transactions = {transaction.id: transaction for transaction in evidence.transactions}
        alerts = {alert.id: alert for alert in evidence.alerts}
        rendered: list[dict[str, Any]] = []

        for claim in claims:
            output_claim = claim.model_dump(mode="json")
            output_claim["evidence_ids"] = [output_claim.pop("evidence_id")]

            if isinstance(claim, TransactionAmountClaim):
                transaction = transactions.get(claim.evidence_id)
                if transaction is None:
                    raise ToolDenied(
                        "Transaction amount claim must cite a current-case transaction"
                    )
                if claim.amount_minor != transaction.amount_minor:
                    raise ToolDenied("Claim amount does not match cited transaction evidence")
                amount_usd = f"USD {claim.amount_minor // 100:,}.{claim.amount_minor % 100:02d}"
                output_claim["statement"] = f"A cited transaction had an amount of {amount_usd}."
            elif isinstance(claim, TransactionDateClaim):
                transaction = transactions.get(claim.evidence_id)
                if transaction is None:
                    raise ToolDenied("Transaction date claim must cite a current-case transaction")
                if claim.transaction_date != transaction.timestamp.date():
                    raise ToolDenied("Claim date does not match cited transaction evidence")
                output_claim["statement"] = (
                    f"A cited transaction occurred on {claim.transaction_date.isoformat()}."
                )
            elif isinstance(claim, TransactionDirectionClaim):
                transaction = transactions.get(claim.evidence_id)
                if transaction is None:
                    raise ToolDenied(
                        "Transaction direction claim must cite a current-case transaction"
                    )
                if claim.direction != transaction.direction:
                    raise ToolDenied("Claim direction does not match cited transaction evidence")
                output_claim["statement"] = f"A cited transaction was a {claim.direction}."
            elif isinstance(claim, AlertRuleClaim):
                alert = alerts.get(claim.evidence_id)
                if alert is None:
                    raise ToolDenied("Alert rule claim must cite a current-case alert")
                if claim.rule_id != alert.rule_id:
                    raise ToolDenied("Claim rule does not match cited alert evidence")
                rule = self._rules_by_id[alert.rule_id]
                typology = rule.get("typology")
                if not isinstance(typology, str) or not typology:
                    raise ValueError(f"Rule {alert.rule_id!r} has no typology")
                output_claim["statement"] = f"The cited alert was generated by the {typology} rule."

            rendered.append(output_claim)

        return rendered

    def _seed_prior_cases(self) -> dict[str, tuple[_SyntheticPriorCase, ...]]:
        seeded: dict[str, tuple[_SyntheticPriorCase, ...]] = {}
        for index, (_, evidence) in enumerate(sorted(self._evidence_by_case.items()), start=1):
            first_alert_date = min(alert.detected_at.date() for alert in evidence.alerts)
            seeded[evidence.customer.id] = (
                _SyntheticPriorCase(
                    case_id=f"HIST-CASE-{index:04d}",
                    customer_id=evidence.customer.id,
                    closed_at=first_alert_date - timedelta(days=365),
                ),
            )
        return seeded

    def _validate_customer_token(
        self,
        evidence: CaseEvidence,
        context: ToolContext,
        arguments: Mapping[str, Any],
    ) -> None:
        customer_token = arguments.get("customer_id")
        if not isinstance(customer_token, str):
            raise TypeError("A run-scoped customer token is required")
        expected_token = self._pii_for_run(context.run_id).token(evidence.customer.id, "CUSTOMER")
        if customer_token != expected_token:
            raise PermissionError("Requested customer is outside the authenticated case")
