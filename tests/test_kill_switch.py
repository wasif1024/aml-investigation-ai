"""GOV-03: with the switch off, new runs are refused and running ones stop at the next step."""

import asyncio
import json
import sqlite3

import pytest
from aml_agent_runtime import (
    RunLimiter,
    RunLimits,
    StoppedRun,
    build_deep_agent_team,
    load_agent_registry,
    run_planned_investigation,
)
from aml_case import CaseAction, CaseState, CaseTransitionError, RunStatus, SQLiteCaseStore
from aml_governance import KillSwitchError, SQLiteKillSwitch
from aml_phase1 import HashChainedAuditLog
from langchain_core.tools import StructuredTool

from tests.test_run_limits import (
    CASE_ID,
    RUN_ID,
    _case_store,
    _LoopingChatAnthropic,
    _run,
)
from tests.test_secure_agent_foundation import _protector, _spending_guard, _tools

OFFICER = "gov-1"


def _switch(tmp_path, audit=None) -> SQLiteKillSwitch:
    return SQLiteKillSwitch(tmp_path / "governance.sqlite", audit)


def _off(switch, reason="Model behaving unexpectedly."):
    return switch.switch_off(actor_id=OFFICER, role="governance_officer", reason=reason)


def test_governance_officer_switches_agents_off_and_on_with_reasons(tmp_path) -> None:
    audit = HashChainedAuditLog()
    switch = _switch(tmp_path, audit)
    assert switch.is_enabled() is True  # on until switched off

    off = _off(switch)
    assert switch.is_enabled() is False
    assert _switch(tmp_path).is_enabled() is False  # persisted
    with pytest.raises(KillSwitchError, match="already switched off"):
        _off(switch)
    on = switch.switch_on(actor_id=OFFICER, role="governance_officer", reason="Fixed.")

    assert switch.is_enabled() is True
    assert switch.history() == (off, on)
    assert (off.enabled, off.reason, on.enabled) == (False, "Model behaving unexpectedly.", True)
    assert audit.verify()
    assert [e.event_type for e in audit.entries] == [
        "kill_switch.switched_off",
        "kill_switch.switched_on",
    ]


@pytest.mark.parametrize(
    "role", ["l1_investigator", "l2_senior_investigator", "mlro", "platform_admin", "auditor"]
)
def test_only_the_governance_officer_may_switch(tmp_path, role) -> None:
    switch = _switch(tmp_path)

    with pytest.raises(KillSwitchError, match="Only the governance officer"):
        switch.switch_off(actor_id="someone", role=role, reason="Stop.")
    assert switch.is_enabled() is True


def test_a_switch_change_needs_a_reason_and_history_is_append_only(tmp_path) -> None:
    switch = _switch(tmp_path)
    with pytest.raises(KillSwitchError, match="reason is required"):
        _off(switch, reason="  ")
    _off(switch)

    with sqlite3.connect(tmp_path / "governance.sqlite") as connection:
        for statement in (
            "UPDATE kill_switch_events SET enabled = 1",
            "DELETE FROM kill_switch_events",
        ):
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                connection.execute(statement)


def test_new_runs_are_refused_and_logged_while_switched_off(tmp_path) -> None:
    switch = _switch(tmp_path)
    store = SQLiteCaseStore(tmp_path / "cases.sqlite", kill_switch=switch)
    store.create(case_id=CASE_ID, customer_id="customer-1", alert_ids=("alert-1",))
    store.transition(
        case_id=CASE_ID,
        action=CaseAction.ASSIGN,
        role="l2_senior_investigator",
        actor_id="l2-1",
        assigned_to="l1-1",
    )
    _off(switch)

    with pytest.raises(CaseTransitionError, match="switched off"):
        store.start_investigation_run(run_id=RUN_ID, case_id=CASE_ID, owner_id="l1-1")

    assert store.get(CASE_ID).state == CaseState.ASSIGNED
    assert store.get_run(RUN_ID) is None
    refused = store.transitions(CASE_ID)[-1]
    assert (refused["action"], refused["actor_id"], refused["reason"]) == (
        "run_refused",
        "l1-1",
        "Agent investigations are switched off.",
    )

    switch.switch_on(actor_id=OFFICER, role="governance_officer", reason="Resumed.")
    assert store.start_investigation_run(run_id=RUN_ID, case_id=CASE_ID, owner_id="l1-1")


def test_a_running_investigation_stops_at_its_next_step(tmp_path) -> None:
    switch = _switch(tmp_path)
    calls: list[str] = []

    def get_case(case_id: str) -> str:
        calls.append(case_id)
        if len(calls) == 2:
            _off(switch, reason="Stop all runs now.")  # flipped mid-run
        return json.dumps({"case_id": case_id, "state": "In review"})

    tools = [
        StructuredTool.from_function(func=get_case, name="get_case", description="Get the case.")
        if tool.name == "get_case"
        else tool
        for tool in _tools()
    ]
    model = _LoopingChatAnthropic(model="claude-3-5-haiku-latest", api_key="sk-test")
    limiter = RunLimiter(RunLimits(), switch=switch)
    agent = build_deep_agent_team(
        model,
        tools,
        load_agent_registry(),
        _protector(),
        _spending_guard(str(tmp_path / "spend.sqlite")),
        run_limiter=limiter,
    )
    case_store = _case_store(tmp_path)

    result = _run(agent, limiter, case_store)

    assert isinstance(result, StoppedRun)
    assert result.limit == "kill_switch"
    assert result.reason == "Run stopped: agent investigations were switched off."
    # The tool call that flipped the switch finished; the very next model step was refused.
    assert len(calls) == 2
    assert model.model_calls == 2
    run = case_store.get_run(RUN_ID)
    assert run.status == RunStatus.STOPPED
    assert run.stop_reason == result.reason
    assert len(run.partial_work["completed_tool_calls"]) == 2
    case = case_store.get(CASE_ID)
    assert case.state == CaseState.IN_REVIEW and case.manual_work is True


def test_a_run_switched_off_before_planning_is_stopped_without_a_model_call(tmp_path) -> None:
    switch = _switch(tmp_path)
    _off(switch)

    class _NeverCalled:
        async def ainvoke(self, input_value, *, context):
            raise AssertionError("The agent must not run while switched off")

    case_store = _case_store(tmp_path)
    result = _run(_NeverCalled(), RunLimiter(RunLimits(), switch=switch), case_store)

    assert result.limit == "kill_switch"
    assert result.partial_work["plan"] is None
    assert case_store.get_run(RUN_ID).status == RunStatus.STOPPED


def test_a_run_without_a_kill_switch_is_refused(tmp_path) -> None:
    with pytest.raises(ValueError, match="GOV-03 kill switch"):
        asyncio.run(
            run_planned_investigation(
                run_id=RUN_ID,
                case_id=CASE_ID,
                case_brief="Review.",
                registry=load_agent_registry(),
                protector=_protector(),
                generator=None,
                store=None,
                agent=None,
                limiter=RunLimiter(RunLimits()),
                stop_recorder=None,
                agent_models={"lead": "claude-haiku-5-5"},
            )
        )
