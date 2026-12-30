import asyncio
import sqlite3
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, TypedDict
from uuid import uuid4

import yaml

_MILLION = Decimal(1_000_000)
_LONG_PROMPT_TOKENS = 100_000


class RunContext(TypedDict):
    run_id: str


class BudgetExceeded(RuntimeError):
    pass


class ModelNotApproved(BudgetExceeded):
    """GOV-01: a model ID that is not on the approved register for this agent."""


class GovernanceAuditSink(Protocol):
    """Matches ``HashChainedAuditLog.append``; governance refusals are recorded here."""

    def append(self, event_type: str, payload: dict[str, Any]) -> Any: ...


@dataclass(frozen=True)
class ModelPricing:
    input_usd_per_million: Decimal
    output_usd_per_million: Decimal
    long_prompt_input_usd_per_million: Decimal | None = None
    long_prompt_output_usd_per_million: Decimal | None = None

    def __post_init__(self) -> None:
        rates = (
            self.input_usd_per_million,
            self.output_usd_per_million,
            self.long_prompt_input_usd_per_million,
            self.long_prompt_output_usd_per_million,
        )
        if any(rate is not None and rate < 0 for rate in rates):
            raise ValueError("Model token rates cannot be negative")
        if (self.long_prompt_input_usd_per_million is None) != (
            self.long_prompt_output_usd_per_million is None
        ):
            raise ValueError("Both long-prompt token rates must be configured together")


@dataclass(frozen=True)
class SpendingPolicy:
    allowed_models: frozenset[str]
    pricing: dict[str, ModelPricing]
    run_token_limit: int
    run_usd_limit: Decimal
    project_usd_limit: Decimal
    max_output_tokens: int
    # GOV-01 approved model register: the one model each agent may use.
    agent_models: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.allowed_models or not self.allowed_models <= self.pricing.keys():
            raise ValueError("Every approved model must have explicit pricing")
        if not set(self.agent_models.values()) <= self.allowed_models:
            raise ValueError("Every assigned agent model must be an approved model")
        if self.run_token_limit <= 0 or self.max_output_tokens <= 0:
            raise ValueError("Token limits must be positive")
        if self.run_usd_limit <= 0 or self.project_usd_limit <= 0:
            raise ValueError("Spending limits must be positive")

    @classmethod
    def load(cls, policy_path: str | Path) -> "SpendingPolicy":
        with Path(policy_path).open(encoding="utf-8") as policy_file:
            raw = yaml.safe_load(policy_file)
        if not isinstance(raw, dict) or raw.get("status") != "approved":
            raise BudgetExceeded("Model spending policy is not approved")

        caps = raw.get("caps")
        agent_models = raw.get("agents")
        raw_pricing = raw.get("pricing")
        if not isinstance(caps, dict) or not isinstance(agent_models, dict):
            raise TypeError("Spending policy must define caps and assigned agent models")
        if not isinstance(raw_pricing, dict):
            raise TypeError("Spending policy must define explicit model pricing")

        pricing: dict[str, ModelPricing] = {}
        for model_name, model_rates in raw_pricing.items():
            if not isinstance(model_name, str) or not isinstance(model_rates, dict):
                raise TypeError("Invalid model pricing entry")
            long_prompt = model_rates.get("long_prompt")
            if long_prompt is not None and not isinstance(long_prompt, dict):
                raise ValueError(f"Invalid long-prompt rates for {model_name}")
            pricing[model_name] = ModelPricing(
                input_usd_per_million=_decimal_rate(model_rates.get("input")),
                output_usd_per_million=_decimal_rate(model_rates.get("output")),
                long_prompt_input_usd_per_million=(
                    _decimal_rate(long_prompt.get("input")) if long_prompt else None
                ),
                long_prompt_output_usd_per_million=(
                    _decimal_rate(long_prompt.get("output")) if long_prompt else None
                ),
            )

        if not all(
            isinstance(name, str) and isinstance(model, str) and model
            for name, model in agent_models.items()
        ):
            raise TypeError("Assigned agent models must map agent names to model IDs")
        allowed_models = frozenset(agent_models.values())
        if "evaluator" in raw:
            allowed_models |= {raw["evaluator"]}
        return cls(
            allowed_models=allowed_models,
            pricing=pricing,
            run_token_limit=_positive_int(caps.get("run_tokens"), "run_tokens"),
            run_usd_limit=_decimal_rate(caps.get("run_usd")),
            project_usd_limit=_decimal_rate(caps.get("project_usd")),
            max_output_tokens=_positive_int(caps.get("call_output_tokens"), "call_output_tokens"),
            agent_models=dict(agent_models),
        )

    def cost(self, model_name: str, input_tokens: int, output_tokens: int) -> Decimal:
        self.assert_model_allowed(model_name)
        rates = self.pricing[model_name]
        if input_tokens > _LONG_PROMPT_TOKENS and (
            rates.long_prompt_input_usd_per_million is not None
        ):
            input_rate = rates.long_prompt_input_usd_per_million
            output_rate = rates.long_prompt_output_usd_per_million
        else:
            input_rate = rates.input_usd_per_million
            output_rate = rates.output_usd_per_million
        if input_rate is None or output_rate is None:
            raise ValueError("Both input and output token rates are required")
        return (
            Decimal(input_tokens) * input_rate + Decimal(output_tokens) * output_rate
        ) / _MILLION

    def assert_model_allowed(self, model_name: str) -> None:
        if model_name not in self.allowed_models or model_name not in self.pricing:
            raise ModelNotApproved(f"Model {model_name!r} is not approved and priced")

    def assert_agent_model(
        self,
        agent_name: str,
        model_name: str,
        audit: GovernanceAuditSink | None = None,
    ) -> None:
        """Refuse, and log, any model that is not the one approved for this agent."""
        assigned = self.agent_models.get(agent_name)
        if assigned is not None and model_name == assigned and model_name in self.pricing:
            return
        if audit is not None:
            audit.append(
                "model.refused",
                {
                    "control": "GOV-01",
                    "agent": agent_name,
                    "model": model_name,
                    "approved_model": assigned,
                },
            )
        raise ModelNotApproved(
            f"Model {model_name!r} is not on the approved register for agent {agent_name!r}"
        )


class SQLiteSpendingLedger:
    def __init__(self, database_path: str, policy: SpendingPolicy):
        if database_path == ":memory:":
            raise ValueError("SQLiteSpendingLedger requires a persistent, file-backed database")
        self._database_path = database_path
        self._policy = policy
        with sqlite3.connect(self._database_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS model_spending_calls (
                    call_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    reserved_tokens INTEGER NOT NULL,
                    reserved_usd TEXT NOT NULL,
                    actual_tokens INTEGER,
                    actual_usd TEXT,
                    status TEXT NOT NULL CHECK (status IN ('reserved', 'unknown', 'settled'))
                )
                """
            )

    def reserve(
        self,
        run_id: str,
        reserved_tokens: int,
        reserved_usd: Decimal,
    ) -> str:
        if not isinstance(run_id, str) or not run_id.strip():
            raise BudgetExceeded("A run ID is required before a model call")
        if reserved_tokens < 0 or reserved_usd < 0:
            raise ValueError("Model reservations cannot be negative")

        call_id = uuid4().hex
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            run_rows = connection.execute(
                """
                SELECT reserved_tokens, reserved_usd, actual_tokens, actual_usd
                FROM model_spending_calls WHERE run_id = ?
                """,
                (run_id,),
            ).fetchall()
            project_rows = connection.execute(
                """
                SELECT reserved_tokens, reserved_usd, actual_tokens, actual_usd
                FROM model_spending_calls
                """
            ).fetchall()
            run_tokens, run_usd = _accounted_totals(run_rows)
            project_usd = _accounted_totals(project_rows)[1]
            if run_tokens + reserved_tokens > self._policy.run_token_limit:
                raise BudgetExceeded("Per-run token limit would be exceeded")
            if run_usd + reserved_usd > self._policy.run_usd_limit:
                raise BudgetExceeded("Per-run spending limit would be exceeded")
            if project_usd + reserved_usd > self._policy.project_usd_limit:
                raise BudgetExceeded("Project spending limit would be exceeded")
            connection.execute(
                """
                INSERT INTO model_spending_calls
                    (call_id, run_id, reserved_tokens, reserved_usd, status)
                VALUES (?, ?, ?, ?, 'reserved')
                """,
                (call_id, run_id, reserved_tokens, str(reserved_usd)),
            )
        return call_id

    def settle(
        self,
        call_id: str,
        model_name: str,
        input_tokens: int | None,
        output_tokens: int | None,
    ) -> None:
        if input_tokens is None or output_tokens is None:
            with sqlite3.connect(self._database_path, timeout=30) as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT status FROM model_spending_calls WHERE call_id = ?",
                    (call_id,),
                ).fetchone()
                if row is None:
                    raise ValueError("Unknown model spending reservation")
                connection.execute(
                    """
                    UPDATE model_spending_calls SET status = 'unknown'
                    WHERE call_id = ? AND status = 'reserved'
                    """,
                    (call_id,),
                )
                connection.commit()
            return
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("Model usage cannot be negative")

        actual_tokens = input_tokens + output_tokens
        actual_usd = self._policy.cost(model_name, input_tokens, output_tokens)
        exceeded: str | None = None
        with sqlite3.connect(self._database_path, timeout=30) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT run_id, reserved_tokens, reserved_usd
                FROM model_spending_calls WHERE call_id = ?
                """,
                (call_id,),
            ).fetchone()
            if row is None:
                raise ValueError("Unknown model spending reservation")
            run_id, reserved_tokens, reserved_usd = row
            connection.execute(
                """
                UPDATE model_spending_calls
                SET actual_tokens = ?, actual_usd = ?, status = 'settled'
                WHERE call_id = ?
                """,
                (actual_tokens, str(actual_usd), call_id),
            )
            if actual_tokens > reserved_tokens or actual_usd > Decimal(reserved_usd):
                exceeded = "Provider usage exceeded its reservation; subsequent calls are blocked"
            else:
                run_rows = connection.execute(
                    """
                    SELECT reserved_tokens, reserved_usd, actual_tokens, actual_usd
                    FROM model_spending_calls WHERE run_id = ?
                    """,
                    (run_id,),
                ).fetchall()
                project_rows = connection.execute(
                    """
                    SELECT reserved_tokens, reserved_usd, actual_tokens, actual_usd
                    FROM model_spending_calls
                    """
                ).fetchall()
                run_tokens, run_usd = _accounted_totals(run_rows)
                project_usd = _accounted_totals(project_rows)[1]
                if (
                    run_tokens > self._policy.run_token_limit
                    or run_usd > self._policy.run_usd_limit
                ):
                    exceeded = "Actual model usage exceeded the per-run spending cap"
                elif project_usd > self._policy.project_usd_limit:
                    exceeded = "Actual model usage exceeded the project spending cap"
            connection.commit()
        if exceeded is not None:
            raise BudgetExceeded(exceeded)


class ModelSpendingGuard:
    def __init__(self, policy: SpendingPolicy, ledger: SQLiteSpendingLedger):
        self.policy = policy
        self.ledger = ledger

    def invoke_sync(
        self,
        run_id: str,
        model: Any,
        messages: list[Any],
        tools: Sequence[Any] | None,
        max_output_tokens: int,
        invoke: Callable[[], Any],
    ) -> Any:
        model_name = model_id(model)
        self.policy.assert_model_allowed(model_name)
        input_tokens = _count_tokens(model, messages, tools)
        call_id = self._reserve(run_id, model_name, input_tokens, max_output_tokens)
        response = invoke()
        self._settle(call_id, model_name, response)
        return response

    async def invoke_async(
        self,
        run_id: str,
        model: Any,
        messages: list[Any],
        tools: Sequence[Any] | None,
        max_output_tokens: int,
        invoke: Callable[[], Awaitable[Any]],
        usage_source: Callable[[Any], Any] | None = None,
    ) -> Any:
        model_name = model_id(model)
        self.policy.assert_model_allowed(model_name)
        input_tokens = await asyncio.to_thread(_count_tokens, model, messages, tools)
        call_id = self._reserve(run_id, model_name, input_tokens, max_output_tokens)
        response = await invoke()
        self._settle(
            call_id, model_name, response if usage_source is None else usage_source(response)
        )
        return response

    def _reserve(
        self, run_id: str, model_name: str, input_tokens: int, max_output_tokens: int
    ) -> str:
        if max_output_tokens <= 0:
            raise BudgetExceeded("A positive maximum output-token limit is required")
        reserved_tokens = input_tokens + max_output_tokens
        reserved_usd = self.policy.cost(model_name, input_tokens, max_output_tokens)
        return self.ledger.reserve(run_id, reserved_tokens, reserved_usd)

    def _settle(self, call_id: str, model_name: str, response: Any) -> None:
        input_tokens, output_tokens = _extract_usage(response)
        self.ledger.settle(call_id, model_name, input_tokens, output_tokens)


def _decimal_rate(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise TypeError("Model pricing rates must be explicit numbers")
    rate = Decimal(str(value))
    if not rate.is_finite() or rate < 0:
        raise ValueError("Model pricing rates must be finite and non-negative")
    return rate


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"Spending policy {name} must be a positive integer")
    return value


def model_id(model: Any) -> str:
    # create_deep_agent also accepts a "provider:model" string.
    model_name = (
        model.rpartition(":")[2] if isinstance(model, str) else getattr(model, "model", None)
    )
    if not isinstance(model_name, str) or not model_name:
        raise BudgetExceeded("Model identifier is unavailable for spending controls")
    return model_name


def _count_tokens(model: Any, messages: list[Any], tools: Sequence[Any] | None) -> int:
    counter = getattr(model, "get_num_tokens_from_messages", None)
    if not callable(counter):
        raise BudgetExceeded("Model does not provide a pre-call token counter")
    token_count = counter(messages, tools=tools)
    if isinstance(token_count, bool) or not isinstance(token_count, int) or token_count < 0:
        raise BudgetExceeded("Model returned an invalid pre-call token count")
    return token_count


def _extract_usage(response: Any) -> tuple[int | None, int | None]:
    if isinstance(response, dict) and "raw" in response:
        response = response["raw"]
    if hasattr(response, "result"):
        response = response.result
    messages = (
        response if isinstance(response, Sequence) and not isinstance(response, str) else [response]
    )
    usage_records = [
        message.usage_metadata
        for message in messages
        if isinstance(getattr(message, "usage_metadata", None), dict)
    ]
    if not usage_records:
        return None, None
    if any("input_tokens" not in usage or "output_tokens" not in usage for usage in usage_records):
        return None, None
    return (
        sum(usage["input_tokens"] for usage in usage_records),
        sum(usage["output_tokens"] for usage in usage_records),
    )


def _accounted_totals(
    rows: Sequence[tuple[int, str, int | None, str | None]],
) -> tuple[int, Decimal]:
    return sum(row[2] if row[2] is not None else row[0] for row in rows), sum(
        (Decimal(row[3]) if row[3] is not None else Decimal(row[1]) for row in rows),
        Decimal(0),
    )
