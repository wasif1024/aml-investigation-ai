import hashlib
import json
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal, Protocol, get_args

from aml_contracts.privacy import PiiProtector
from aml_contracts.tools import ALL_TOOLS, is_allowed
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

_PROTECTOR_CACHE_SIZE = 64


class ToolDenied(PermissionError):
    """A tool call failed its role, scope, or input policy."""


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CaseInput(StrictInput):
    case_id: str = Field(min_length=1, max_length=128)


class TransactionsInput(StrictInput):
    customer_id: str = Field(min_length=1, max_length=128)
    start_date: date
    end_date: date
    page: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_window(self) -> "TransactionsInput":
        if self.end_date < self.start_date:
            raise ValueError("end_date must not precede start_date")
        if (self.end_date - self.start_date).days > 180:
            raise ValueError("transaction window exceeds 180 days")
        return self


class AlertInput(StrictInput):
    alert_id: str = Field(min_length=1, max_length=128)


class CustomerInput(StrictInput):
    customer_id: str = Field(min_length=1, max_length=128)


class CounterpartyGraphInput(CustomerInput):
    depth: int = Field(default=1, ge=1, le=2)


class EvidenceClaim(StrictInput):
    evidence_id: str = Field(min_length=1, max_length=128)


class TransactionAmountClaim(EvidenceClaim):
    type: Literal["transaction_amount"]
    amount_minor: int = Field(ge=0, strict=True)


class TransactionDateClaim(EvidenceClaim):
    type: Literal["transaction_date"]
    transaction_date: date


class TransactionDirectionClaim(EvidenceClaim):
    type: Literal["transaction_direction"]
    direction: Literal["deposit", "outflow"]


class AlertRuleClaim(EvidenceClaim):
    type: Literal["alert_rule"]
    rule_id: str = Field(min_length=1, max_length=32)


Claim = Annotated[
    TransactionAmountClaim | TransactionDateClaim | TransactionDirectionClaim | AlertRuleClaim,
    Field(discriminator="type"),
]

DraftLimitation = Literal[
    "case_scoped_evidence",
    "alert_linked_activity_only",
    "synthetic_prior_case_metadata",
    "direct_counterparties_only",
    "no_expected_activity_baseline",
]


DraftRecommendation = Literal["close", "escalate", "request_information"]
DraftConfidence = Literal["low", "medium", "high"]


class InvestigationDraft(StrictInput):
    """AGT-05: every draft states one recommendation, a confidence level and limitations."""

    claims: list[Claim] = Field(min_length=1, max_length=100)
    recommendation: DraftRecommendation
    confidence: DraftConfidence
    limitations: list[DraftLimitation] = Field(
        min_length=1,
        max_length=len(get_args(DraftLimitation)),
        json_schema_extra={"uniqueItems": True},
    )

    @field_validator("limitations")
    @classmethod
    def limitations_are_unique(cls, value: list[DraftLimitation]) -> list[DraftLimitation]:
        if len(set(value)) != len(value):
            raise ValueError("limitations must not repeat a code")
        return value


class DraftInput(CaseInput):
    draft: InvestigationDraft


INPUT_MODELS: dict[str, type[BaseModel]] = {
    "get_case": CaseInput,
    "get_transactions": TransactionsInput,
    "explain_rule_hit": AlertInput,
    "get_customer_profile": CustomerInput,
    "get_counterparty_graph": CounterpartyGraphInput,
    "search_prior_cases": CustomerInput,
    "submit_draft": DraftInput,
}


@dataclass(frozen=True)
class AgentIdentity:
    agent_name: str
    run_id: str
    case_id: str


@dataclass(frozen=True)
class ToolContext:
    agent_name: str
    run_id: str
    case_id: str


@dataclass(frozen=True)
class ToolAuditEvent:
    run_id: str
    agent_name: str
    tool_name: str
    input_hash: str
    output_hash: str | None
    status: Literal["success", "refused", "failed"]


class ToolBackend(Protocol):
    async def execute(
        self, tool_name: str, context: ToolContext, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...

    async def customer_belongs_to_case(
        self, case_id: str, customer_token: str, run_id: str
    ) -> bool: ...

    async def alert_belongs_to_case(self, case_id: str, alert_id: str) -> bool: ...

    def known_identifiers(self) -> Mapping[str, str]:
        """Raw names and IDs the backend holds, mapped to their token category (NFR-09).

        The gateway redacts each of them wherever it appears, including free-text memos.
        """
        ...


class AuditSink(Protocol):
    def append(self, event: ToolAuditEvent) -> None: ...


def _digest(value: Any) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ToolGateway:
    def __init__(
        self,
        backend: ToolBackend,
        audit: AuditSink,
        pii_for_run: Callable[[str], PiiProtector],
    ):
        self._backend = backend
        self._audit = audit
        self._pii_for_run = pii_for_run
        self._protectors: OrderedDict[str, PiiProtector] = OrderedDict()

    def _protector(self, run_id: str) -> PiiProtector:
        """The run's protector plus every identifier the backend knows, cached per run."""
        protector = self._protectors.get(run_id)
        if protector is None:
            protector = self._pii_for_run(run_id).with_known_values(
                self._backend.known_identifiers()
            )
            self._protectors[run_id] = protector
            if len(self._protectors) > _PROTECTOR_CACHE_SIZE:
                self._protectors.popitem(last=False)
        else:
            self._protectors.move_to_end(run_id)
        return protector

    async def invoke(
        self,
        identity: AgentIdentity,
        tool_name: str,
        raw_arguments: Mapping[str, Any],
    ) -> dict[str, Any]:
        input_hash = _digest(raw_arguments)
        if tool_name not in ALL_TOOLS or not is_allowed(identity.agent_name, tool_name):
            self._record(identity, tool_name, input_hash, None, "refused")
            raise ToolDenied("Tool call is not allowed for this agent")

        try:
            arguments = INPUT_MODELS[tool_name].model_validate(raw_arguments)
        except ValidationError as error:
            self._record(identity, tool_name, input_hash, None, "refused")
            raise ToolDenied("Tool arguments failed schema validation") from error

        status: Literal["success", "refused", "failed"] = "failed"
        output_hash: str | None = None
        try:
            try:
                self._validate_case_id(identity, tool_name, arguments)
                await self._validate_customer_scope(identity, tool_name, arguments)
                await self._validate_alert_scope(identity, tool_name, arguments)
            except ToolDenied:
                status = "refused"
                raise
            except ValidationError as error:
                status = "refused"
                raise ToolDenied("Tool arguments failed case-scope validation") from error

            try:
                result = await self._backend.execute(
                    tool_name,
                    ToolContext(identity.agent_name, identity.run_id, identity.case_id),
                    arguments.model_dump(mode="json"),
                )
            except ToolDenied:
                status = "refused"
                raise
            if not isinstance(result, Mapping):
                raise TypeError("Tool backend must return a JSON object")
            safe_result = self._protector(identity.run_id).sanitize_payload(dict(result))
            if not isinstance(safe_result, dict):
                raise TypeError("Sanitized tool result must be a JSON object")
            json.dumps(safe_result, allow_nan=False)
            output_hash = _digest(safe_result)
            status = "success"
            return safe_result
        finally:
            self._record(identity, tool_name, input_hash, output_hash, status)

    def _validate_case_id(
        self, identity: AgentIdentity, tool_name: str, arguments: BaseModel
    ) -> None:
        supplied = getattr(arguments, "case_id", identity.case_id)
        if supplied != identity.case_id:
            raise ToolDenied("Requested case is outside this agent run")

    async def _validate_customer_scope(
        self, identity: AgentIdentity, tool_name: str, arguments: BaseModel
    ) -> None:
        customer_id = getattr(arguments, "customer_id", None)
        if customer_id is not None and not await self._backend.customer_belongs_to_case(
            identity.case_id, customer_id, identity.run_id
        ):
            raise ToolDenied("Requested customer is outside this agent run")

    async def _validate_alert_scope(
        self, identity: AgentIdentity, tool_name: str, arguments: BaseModel
    ) -> None:
        alert_id = getattr(arguments, "alert_id", None)
        if alert_id is not None and not await self._backend.alert_belongs_to_case(
            identity.case_id, alert_id
        ):
            raise ToolDenied("Requested alert is outside this agent run")

    def _record(
        self,
        identity: AgentIdentity,
        tool_name: str,
        input_hash: str,
        output_hash: str | None,
        status: Literal["success", "refused", "failed"],
    ) -> None:
        self._audit.append(
            ToolAuditEvent(
                identity.run_id,
                identity.agent_name,
                tool_name,
                input_hash,
                output_hash,
                status,
            )
        )
