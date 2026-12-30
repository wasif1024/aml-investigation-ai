"""AGT-06 / NFR-11: bounded runs that stop, save partial work and flag the case."""

import asyncio
import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from aml_agent_runtime import (
    ModelPricing,
    ModelSpendingGuard,
    RunLimiter,
    RunLimitExceeded,
    RunLimits,
    SpendingPolicy,
    SQLiteSpendingLedger,
    StoppedRun,
    build_deep_agent_team,
    load_agent_registry,
    run_planned_investigation,
)
from aml_case import (
    CaseAction,
    CaseState,
    CaseTransitionError,
    RunStatus,
    SQLiteCaseStore,
)
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool, ToolException

from tests.test_secure_agent_foundation import (
    _agent_models,
    _plan,
    _protector,
    _RecordingChatAnthropic,
    _spending_guard,
    _SwitchOn,
    _tools,
)

RUN_ID = "run-1"
CASE_ID = "case-1"
CASE_BRIEF = "Review the supplied case evidence."


class _PlanGenerator:
    async def generate(self, case_brief: str, *, run_id: str):
        return _plan()


class _PlanStore:
    def __init__(self) -> None:
        self.saved = {}

    def save(self, run_id, case_id, plan) -> None:
        self.saved[(run_id, case_id)] = plan

    def get(self, run_id, case_id):
        return self.saved.get((run_id, case_id))


class _LoopingChatAnthropic(_RecordingChatAnthropic):
    """Never finishes: calls get_case on every turn, like a stuck agent."""

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.model_calls += 1
        response = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_case",
                    "args": {"case_id": CASE_ID},
                    "id": f"loop-{self.model_calls}",
                    "type": "tool_call",
                }
            ],
        )
        return ChatResult(generations=[ChatGeneration(message=response)])


def _get_case_tool() -> StructuredTool:
    def get_case(case_id: str) -> str:
        return json.dumps({"case_id": case_id, "state": "In review"})

    return StructuredTool.from_function(
        func=get_case, name="get_case", description="Return the current case."
    )


def _team_tools() -> list:
    return [_get_case_tool() if tool.name == "get_case" else tool for tool in _tools()]


def _case_store(tmp_path) -> SQLiteCaseStore:
    store = SQLiteCaseStore(str(tmp_path / "cases.sqlite"))
    store.create(case_id=CASE_ID, customer_id="customer-1", alert_ids=("alert-1",))
    store.transition(
        case_id=CASE_ID,
        action=CaseAction.ASSIGN,
        role="l2_senior_investigator",
        actor_id="l2-1",
        assigned_to="l1-1",
    )
    store.start_investigation_run(run_id=RUN_ID, case_id=CASE_ID, owner_id="l1-1")
    return store


def _run(agent, limiter, case_store, plan_store=None):
    if limiter.switch is None:
        limiter.switch = _SwitchOn()  # these tests are about limits, not the kill switch
    return asyncio.run(
        run_planned_investigation(
            run_id=RUN_ID,
            case_id=CASE_ID,
            case_brief=CASE_BRIEF,
            registry=load_agent_registry(),
            protector=_protector(),
            generator=_PlanGenerator(),
            store=plan_store or _PlanStore(),
            agent=agent,
            limiter=limiter,
            stop_recorder=case_store,
            agent_models=_agent_models("claude-3-5-haiku-latest"),
        )
    )


def _looping_team(tmp_path, limiter, spending_guard=None):
    model = _LoopingChatAnthropic(model="claude-3-5-haiku-latest", api_key="sk-test")
    agent = build_deep_agent_team(
        model,
        _team_tools(),
        load_agent_registry(),
        _protector(),
        spending_guard or _spending_guard(str(tmp_path / "spend.sqlite")),
        run_limiter=limiter,
    )
    return model, agent


def _assert_stopped_and_flagged(case_store: SQLiteCaseStore, reason: str):
    run = case_store.get_run(RUN_ID)
    case = case_store.get(CASE_ID)
    assert run.status == RunStatus.STOPPED
    assert run.stop_reason == reason
    assert run.stopped_at is not None
    assert case.state == CaseState.IN_REVIEW  # NFR-11: the case keeps its state
    assert case.manual_work is True
    with sqlite3.connect(case_store._database_path) as connection:
        last = connection.execute(
            "SELECT action, role, actor_id, from_state, to_state, reason "
            "FROM case_transitions ORDER BY transition_id DESC LIMIT 1"
        ).fetchone()
    assert last == ("stop_run", "system", "agent_runtime", "In review", "In review", reason)
    return run


def test_tool_call_limit_stops_run_saves_partial_work_and_flags_case(tmp_path) -> None:
    limiter = RunLimiter(RunLimits(max_steps=50, max_tool_calls=3, max_seconds=300))
    case_store = _case_store(tmp_path)
    plan_store = _PlanStore()
    model, agent = _looping_team(tmp_path, limiter)

    result = _run(agent, limiter, case_store, plan_store)

    assert isinstance(result, StoppedRun)
    assert result.limit == "tool_calls"
    run = _assert_stopped_and_flagged(case_store, result.reason)
    work = run.partial_work
    assert work == result.partial_work
    assert work["outcome"] == "stopped"
    assert work["limit"] == "tool_calls"
    assert work["plan"] == _plan().model_dump()
    assert plan_store.get(RUN_ID, CASE_ID) == _plan()
    assert work["usage"]["tool_calls"] == 3
    assert [call["tool"] for call in work["completed_tool_calls"]] == ["get_case"] * 3
    assert json.loads(work["completed_tool_calls"][0]["output"])["case_id"] == CASE_ID
    assert work["limits"] == {"max_steps": 50, "max_tool_calls": 3, "max_seconds": 300}
    # The fourth model turn asked for a fourth tool call, which was refused before it ran.
    assert model.model_calls == 4
    assert limiter.snapshot(RUN_ID) is None


def test_step_limit_counts_the_planner_and_every_agent_model_call(tmp_path) -> None:
    limiter = RunLimiter(RunLimits(max_steps=3, max_tool_calls=60, max_seconds=300))
    case_store = _case_store(tmp_path)
    model, agent = _looping_team(tmp_path, limiter)

    result = _run(agent, limiter, case_store)

    assert result.limit == "steps"
    _assert_stopped_and_flagged(case_store, result.reason)
    # Planner (1) plus two lead turns; the third agent turn is refused before the model.
    assert model.model_calls == 2
    assert result.partial_work["usage"]["model_steps"] == 3
    assert len(result.partial_work["completed_tool_calls"]) == 2


def test_wall_clock_limit_is_checked_before_each_step(tmp_path) -> None:
    now = [0.0]

    def clock() -> float:
        now[0] += 40.0
        return now[0]

    limiter = RunLimiter(RunLimits(max_steps=50, max_tool_calls=60, max_seconds=300), clock)
    case_store = _case_store(tmp_path)
    _, agent = _looping_team(tmp_path, limiter)

    result = _run(agent, limiter, case_store)

    assert result.limit == "wall_clock"
    _assert_stopped_and_flagged(case_store, result.reason)


def test_wall_clock_deadline_cancels_a_hung_run(tmp_path) -> None:
    class _HungAgent:
        async def ainvoke(self, input_value, *, context):
            await asyncio.sleep(10)

    limiter = RunLimiter(RunLimits(max_steps=50, max_tool_calls=60, max_seconds=0.05))
    case_store = _case_store(tmp_path)

    result = _run(_HungAgent(), limiter, case_store)

    assert result.limit == "wall_clock"
    assert result.partial_work["plan"] == _plan().model_dump()
    _assert_stopped_and_flagged(case_store, result.reason)


def test_token_cap_stops_the_run_through_the_same_path(tmp_path) -> None:
    model_name = "claude-3-5-haiku-latest"
    policy = SpendingPolicy(
        allowed_models=frozenset({model_name}),
        pricing={model_name: ModelPricing(Decimal(1), Decimal(2))},
        run_token_limit=250,  # each fake call reserves 100 input tokens plus output
        run_usd_limit=Decimal("0.10"),
        project_usd_limit=Decimal(10),
        max_output_tokens=50,
        agent_models=_agent_models(model_name),
    )
    guard = ModelSpendingGuard(policy, SQLiteSpendingLedger(str(tmp_path / "s.sqlite"), policy))
    limiter = RunLimiter(RunLimits())
    case_store = _case_store(tmp_path)
    _, agent = _looping_team(tmp_path, limiter, guard)

    result = _run(agent, limiter, case_store)

    assert result.limit == "tokens"
    _assert_stopped_and_flagged(case_store, result.reason)


def test_failed_run_is_recorded_with_partial_work_then_reraised(tmp_path) -> None:
    class _FailingAgent:
        async def ainvoke(self, input_value, *, context):
            raise ToolException("Tool is not permitted for this agent role")

    limiter = RunLimiter(RunLimits())
    case_store = _case_store(tmp_path)

    with pytest.raises(ToolException):
        _run(_FailingAgent(), limiter, case_store)

    run = _assert_stopped_and_flagged(case_store, "Run failed: ToolException.")
    assert run.partial_work["outcome"] == "failed"
    assert run.partial_work["limit"] is None
    assert run.partial_work["plan"] == _plan().model_dump()


def test_partial_work_is_sanitized_before_it_is_saved(tmp_path) -> None:
    class _LeakyThenStuckAgent:
        async def ainvoke(self, input_value, *, context):
            from langchain_core.messages import ToolMessage

            limiter.record_tool_result(
                RUN_ID,
                "get_case",
                ToolMessage(content="Contact alice@example.com", tool_call_id="t1"),
            )
            raise RunLimitExceeded("tool_calls")

    limiter = RunLimiter(RunLimits())
    case_store = _case_store(tmp_path)

    result = _run(_LeakyThenStuckAgent(), limiter, case_store)

    saved = case_store.get_run(RUN_ID).partial_work
    assert "alice@example.com" not in json.dumps(saved)
    assert saved == result.partial_work
    _protector().assert_clean(saved)


def test_stop_requires_a_running_run(tmp_path) -> None:
    case_store = _case_store(tmp_path)
    case_store.stop_investigation_run(run_id=RUN_ID, reason="Stopped.", partial_work={})

    with pytest.raises(CaseTransitionError, match="not running"):
        case_store.stop_investigation_run(run_id=RUN_ID, reason="Again.", partial_work={})
    with pytest.raises(CaseTransitionError, match="Unknown run"):
        case_store.stop_investigation_run(run_id="missing", reason="Stopped.", partial_work={})
    with pytest.raises(CaseTransitionError, match="reason is required"):
        case_store.stop_investigation_run(run_id=RUN_ID, reason=" ", partial_work={})


def test_run_limits_are_validated_and_loaded_only_from_an_approved_policy(tmp_path) -> None:
    for bad in ({"max_steps": 0}, {"max_tool_calls": True}, {"max_seconds": 0}):
        with pytest.raises(ValueError):
            RunLimits(**bad)

    with pytest.raises(ValueError, match="not approved"):
        RunLimits.load("config/claude-policy.yaml")  # still a draft pending governance

    approved = tmp_path / "policy.yaml"
    draft = (
        Path("config/claude-policy.yaml")
        .read_text(encoding="utf-8")
        .replace("status: draft", "status: approved", 1)
    )
    approved.write_text(draft, encoding="utf-8")
    assert RunLimits.load(approved) == RunLimits(max_steps=50, max_tool_calls=60, max_seconds=300)


def test_limit_middleware_fails_closed_without_a_run_id(tmp_path) -> None:
    model, agent = _looping_team(tmp_path, RunLimiter(RunLimits()))

    with pytest.raises(ValueError, match="Run context is required"):
        asyncio.run(agent.ainvoke({"messages": [("user", "Review this case.")]}, context={}))
    assert model.model_calls == 0
