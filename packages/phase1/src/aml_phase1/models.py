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
