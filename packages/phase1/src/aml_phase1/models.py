from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Customer:
    id: str
    name: str
    jurisdiction: str = "FICTIONAL"


@dataclass(frozen=True)
class Account:
    id: str
    customer_id: str


@dataclass(frozen=True)
class Transaction:
    id: str
    account_id: str
    customer_id: str
    timestamp: datetime
    amount_minor: int
    direction: str
    counterparty_id: str
    counterparty_jurisdiction: str = "FICTIONAL"
    memo: str | None = None


@dataclass(frozen=True)
class GroundTruth:
    typology: str
    customer_id: str
    account_id: str
    transaction_ids: tuple[str, ...] = ()
    near_miss: bool = False
    memo: str | None = None


@dataclass(frozen=True)
class Alert:
    id: str
    customer_id: str
    account_id: str
    rule_id: str
    rule_version: int
    detected_at: datetime
    evidence_ids: tuple[str, ...]


@dataclass
class Case:
    id: str
    customer_id: str
    state: str
    alert_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CaseEvidence:
    case_id: str
    state: str
    customer: Customer
    accounts: tuple[Account, ...]
    alerts: tuple[Alert, ...]
    transactions: tuple[Transaction, ...]

    def to_backend_payload(self) -> dict[str, object]:
        """Return raw data for ToolGateway; the case ID stays in verified run context."""
        return {
            "state": self.state,
            "customer": {
                "customer_id": self.customer.id,
                "name": self.customer.name,
                "jurisdiction": self.customer.jurisdiction,
            },
            "accounts": [
                {"account_id": account.id, "customer_id": account.customer_id}
                for account in self.accounts
            ],
            "alerts": [
                {
                    "alert_id": alert.id,
                    "customer_id": alert.customer_id,
                    "account_id": alert.account_id,
                    "rule_id": alert.rule_id,
                    "rule_version": alert.rule_version,
                    "detected_at": alert.detected_at.isoformat(),
                    "evidence_ids": list(alert.evidence_ids),
                }
                for alert in self.alerts
            ],
            "transactions": [
                {
                    "transaction_id": transaction.id,
                    "account_id": transaction.account_id,
                    "customer_id": transaction.customer_id,
                    "timestamp": transaction.timestamp.isoformat(),
                    "amount_minor": transaction.amount_minor,
                    "direction": transaction.direction,
                    "counterparty_id": transaction.counterparty_id,
                    "counterparty_jurisdiction": transaction.counterparty_jurisdiction,
                    "memo": transaction.memo,
                }
                for transaction in self.transactions
            ],
        }


@dataclass(frozen=True)
class Dataset:
    seed: int
    customers: tuple[Customer, ...]
    accounts: tuple[Account, ...]
    transactions: tuple[Transaction, ...]


@dataclass(frozen=True)
class EvaluationFixture:
    dataset: Dataset
    ground_truth: tuple[GroundTruth, ...]
