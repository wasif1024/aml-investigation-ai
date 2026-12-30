"""OBS-02: every trace carries case ID, run ID, model ID and prompt version."""

import asyncio
import json

import pytest
from aml_agent_runtime import (
    RunLimiter,
    RunLimits,
    ScriptedChatModel,
    StructuredPlanGenerator,
    build_deep_agent_team,
    load_agent_registry,
    run_planned_investigation,
)
from aml_agent_runtime.tracing import UnredactedTracingError, trace_tags
from langchain_core.tracers.langchain import wait_for_all_tracers
from langsmith.run_helpers import tracing_context

from tests.test_run_limits import CASE_ID, RUN_ID, _case_store, _PlanStore
from tests.test_secure_agent_foundation import (
    _agent_models,
    _plan,
    _protector,
    _RecordingChatAnthropic,
    _spending_guard,
    _SwitchOn,
    _tools,
)
from tests.test_trace_redaction import _client, _Recorder, _RecordingClient

MODEL = "claude-3-5-haiku-latest"
SPECIALISTS = [
    "transaction_analyst",
    "customer_profile_analyst",
    "network_analyst",
    "narrative_writer",
]


def _traced_investigation(tmp_path):
    registry = load_agent_registry()
    limiter = RunLimiter(RunLimits(), switch=_SwitchOn())
    agent = build_deep_agent_team(
        _RecordingChatAnthropic(model=MODEL, api_key="sk-test"),
        _tools(),
        registry,
        _protector(),
        _spending_guard(str(tmp_path / "spend.sqlite")),
        run_limiter=limiter,
    )
    planner = StructuredPlanGenerator(
        ScriptedChatModel([json.dumps(_plan().model_dump())]), SPECIALISTS
    )
    case_store = _case_store(tmp_path)
    recorder = _Recorder()
    with tracing_context(client=_client(recorder), enabled=True, project_name="tags-test"):
        asyncio.run(
            run_planned_investigation(
                run_id=RUN_ID,
                case_id=CASE_ID,
                case_brief="Review the supplied case evidence.",
                registry=registry,
                protector=_protector(),
                generator=planner,
                store=_PlanStore(),
                agent=agent,
                limiter=limiter,
                stop_recorder=case_store,
                agent_models=_agent_models(MODEL),
            )
        )
    wait_for_all_tracers()
    created = [json.loads(body) for method, _, body in recorder.requests if method == "POST"]
    return registry, case_store, created


def test_every_exported_run_carries_case_run_model_and_prompt_tags(tmp_path) -> None:
    registry, _, created = _traced_investigation(tmp_path)

    assert len(created) >= 5
    names = {run["name"] for run in created}
    assert "invoke_structured" in names  # the rehearsal planner's call is tagged too
    assert {"task", "lead"} & names
    lead_version = registry.agents["lead"].prompt.version
    for run in created:
        metadata = run["extra"]["metadata"]
        assert metadata["case_id"] == CASE_ID
        assert metadata["run_id"] == RUN_ID
        assert metadata["agent_models"] == _agent_models(MODEL)
        assert metadata["prompt_versions"]["lead"] == str(lead_version)
        assert metadata["prompt_and_skill_pins"] == dict(registry.pins)
        assert {
            "aml-investigation",
            f"case:{CASE_ID}",
            f"run:{RUN_ID}",
            f"model:{MODEL}",
            f"prompt:lead:v{lead_version}",
        } <= set(run["tags"])


def test_a_trace_matches_its_case_and_audit_records(tmp_path) -> None:
    _, case_store, created = _traced_investigation(tmp_path)

    run_ids = {run["extra"]["metadata"]["run_id"] for run in created}
    case_ids = {run["extra"]["metadata"]["case_id"] for run in created}
    assert run_ids == {RUN_ID} and case_ids == {CASE_ID}
    run = case_store.get_run(RUN_ID)
    assert run.case_id == CASE_ID
    assert any(row["action"] == "start_run" for row in case_store.transitions(CASE_ID))


def test_trace_tags_are_built_from_the_registers() -> None:
    tags, metadata = trace_tags(
        case_id="CASE-9",
        run_id="run-9",
        agent_models={"lead": "m-1", "transaction_analyst": "m-1"},
        prompt_pins={"prompt:lead": "3:abc", "skill:x": "1:def"},
    )

    assert tags == ["aml-investigation", "case:CASE-9", "run:run-9", "model:m-1", "prompt:lead:v3"]
    assert metadata["prompt_versions"] == {"lead": "3"}
    for missing in ({"case_id": " "}, {"agent_models": {}}, {"prompt_pins": {}}):
        arguments = {
            "case_id": "CASE-9",
            "run_id": "run-9",
            "agent_models": {"lead": "m-1"},
            "prompt_pins": {"prompt:lead": "3:abc"},
            **missing,
        }
        with pytest.raises(ValueError):
            trace_tags(**arguments)


@pytest.mark.parametrize("client_kind", ["none", "no_anonymizer"])
def test_a_run_is_refused_when_tracing_would_bypass_redaction(tmp_path, client_kind) -> None:
    class _NeverCalled:
        async def ainvoke(self, input_value, *, context):
            raise AssertionError("No agent step may run without trace redaction")

    client = (
        None
        if client_kind == "none"
        else _RecordingClient(
            api_url="http://localhost:1",
            api_key="test-not-a-key",
            auto_batch_tracing=False,
            info={},
        )
    )
    if client is not None:
        client.recorder = _Recorder()
    case_store = _case_store(tmp_path)

    with (
        tracing_context(client=client, enabled=True, project_name="unsafe"),
        pytest.raises(UnredactedTracingError),
    ):
        asyncio.run(
            run_planned_investigation(
                run_id=RUN_ID,
                case_id=CASE_ID,
                case_brief="Review the supplied case evidence.",
                registry=load_agent_registry(),
                protector=_protector(),
                generator=None,
                store=_PlanStore(),
                agent=_NeverCalled(),
                limiter=RunLimiter(RunLimits(), switch=_SwitchOn()),
                stop_recorder=case_store,
                agent_models=_agent_models(MODEL),
            )
        )
    assert client is None or client.recorder.requests == []
