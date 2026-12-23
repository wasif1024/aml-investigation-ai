import sqlite3
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from aml_agent_runtime import (
    BudgetExceeded,
    ModelPricing,
    ModelSpendingGuard,
    SpendingPolicy,
    SQLiteSpendingLedger,
)
from langchain_core.messages import AIMessage, HumanMessage


class _TokenCountingModel:
    model = "test-haiku"

    def __init__(self, token_count: int):
        self.token_count = token_count

    def get_num_tokens_from_messages(self, messages, tools=None):
        return self.token_count


class _UncountedModel:
    model = "test-haiku"


def _policy(
    *,
    run_tokens: int = 100,
    run_usd: str = "1",
    project_usd: str = "1",
    max_output_tokens: int = 5,
) -> SpendingPolicy:
    model_name = "test-haiku"
    return SpendingPolicy(
        allowed_models=frozenset({model_name}),
        pricing={
            model_name: ModelPricing(
                input_usd_per_million=Decimal(2),
                output_usd_per_million=Decimal(4),
            )
        },
        run_token_limit=run_tokens,
        run_usd_limit=Decimal(run_usd),
        project_usd_limit=Decimal(project_usd),
        max_output_tokens=max_output_tokens,
    )


def test_run_token_limit_blocks_provider_before_handler(tmp_path) -> None:
    policy = _policy(run_tokens=9, max_output_tokens=5)
    ledger = SQLiteSpendingLedger(str(tmp_path / "spending.sqlite"), policy)
    guard = ModelSpendingGuard(policy, ledger)
    handler_called = False

    def invoke() -> AIMessage:
        nonlocal handler_called
        handler_called = True
        return AIMessage(content="should not run")

    with pytest.raises(BudgetExceeded, match="Per-run token limit"):
        guard.invoke_sync(
            run_id="run-1",
            model=_TokenCountingModel(5),
            messages=[HumanMessage(content="Review this case.")],
            tools=[],
            max_output_tokens=5,
            invoke=invoke,
        )

    assert not handler_called


def test_project_cap_is_persistent_across_run_ids(tmp_path) -> None:
    database_path = str(tmp_path / "spending.sqlite")
    policy = _policy(project_usd="0.000015", max_output_tokens=5)

    def try_reserve(run_id: str) -> bool:
        ledger = SQLiteSpendingLedger(database_path, policy)
        try:
            ledger.reserve(run_id, 10, Decimal("0.00001"))
        except BudgetExceeded:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(try_reserve, ("run-1", "run-2")))
    assert sorted(results) == [False, True]


def test_usage_settlement_counts_cached_input_at_full_input_rate(tmp_path) -> None:
    database_path = str(tmp_path / "spending.sqlite")
    policy = _policy()
    ledger = SQLiteSpendingLedger(database_path, policy)
    guard = ModelSpendingGuard(policy, ledger)

    response = guard.invoke_sync(
        run_id="run-1",
        model=_TokenCountingModel(10),
        messages=[HumanMessage(content="Review this case.")],
        tools=[],
        max_output_tokens=5,
        invoke=lambda: AIMessage(
            content="done",
            usage_metadata={
                "input_tokens": 10,
                "output_tokens": 2,
                "total_tokens": 12,
                "input_token_details": {"cache_read": 10},
            },
        ),
    )

    assert response.content == "done"
    with sqlite3.connect(database_path) as connection:
        actual_tokens, actual_usd, status = connection.execute(
            """
            SELECT actual_tokens, actual_usd, status
            FROM model_spending_calls WHERE run_id = 'run-1'
            """
        ).fetchone()
    assert actual_tokens == 12
    assert Decimal(actual_usd) == Decimal("0.000028")
    assert status == "settled"


def test_missing_usage_keeps_reservation_charged(tmp_path) -> None:
    database_path = str(tmp_path / "spending.sqlite")
    policy = _policy(run_tokens=15, max_output_tokens=5)
    ledger = SQLiteSpendingLedger(database_path, policy)
    guard = ModelSpendingGuard(policy, ledger)

    guard.invoke_sync(
        run_id="run-1",
        model=_TokenCountingModel(10),
        messages=[HumanMessage(content="Review this case.")],
        tools=[],
        max_output_tokens=5,
        invoke=lambda: AIMessage(content="usage unavailable"),
    )

    with pytest.raises(BudgetExceeded, match="Per-run token limit"):
        ledger.reserve("run-1", 1, Decimal(0))
    with sqlite3.connect(database_path) as connection:
        status = connection.execute(
            "SELECT status FROM model_spending_calls WHERE run_id = 'run-1'"
        ).fetchone()[0]
    assert status == "unknown"


def test_draft_policy_cannot_be_loaded_for_model_calls() -> None:
    with pytest.raises(BudgetExceeded, match="not approved"):
        SpendingPolicy.load("config/claude-policy.yaml")


def test_uncounted_model_is_rejected_before_provider_handler(tmp_path) -> None:
    policy = _policy()
    guard = ModelSpendingGuard(
        policy, SQLiteSpendingLedger(str(tmp_path / "spending.sqlite"), policy)
    )
    handler_called = False

    def invoke() -> AIMessage:
        nonlocal handler_called
        handler_called = True
        return AIMessage(content="should not run")

    with pytest.raises(BudgetExceeded, match="pre-call token counter"):
        guard.invoke_sync(
            run_id="run-1",
            model=_UncountedModel(),
            messages=[HumanMessage(content="Review this case.")],
            tools=[],
            max_output_tokens=5,
            invoke=invoke,
        )

    assert not handler_called
