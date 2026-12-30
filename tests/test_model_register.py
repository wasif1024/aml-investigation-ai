"""GOV-01: agents use only the model approved for them, refused and logged before any call."""

import asyncio
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from aml_agent_runtime import (
    ModelNotApproved,
    ModelPricing,
    ModelSpendingGuard,
    RunLimiter,
    RunLimits,
    SpendingPolicy,
    SQLiteSpendingLedger,
    StructuredPlanGenerator,
    build_deep_agent_team,
    load_agent_registry,
    run_planned_investigation,
)
from aml_agent_runtime.middleware import ModelSpendingMiddleware
from aml_contracts.tools import AGENT_TOOLS
from aml_phase1 import HashChainedAuditLog
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage

from tests.test_secure_agent_foundation import (
    _agent_models,
    _plan,
    _protector,
    _RecordingChatAnthropic,
    _spending_guard,
    _SwitchOn,
    _tools,
)

APPROVED = "claude-3-5-haiku-latest"
UNLISTED = "claude-unlisted-model"
SPECIALISTS = [name for name in AGENT_TOOLS if name != "lead"]


def _model(name: str) -> _RecordingChatAnthropic:
    return _RecordingChatAnthropic(model=name, api_key="sk-test")


def _guard(tmp_path, agent_models: dict[str, str], models=(APPROVED,)) -> ModelSpendingGuard:
    policy = SpendingPolicy(
        allowed_models=frozenset(models),
        pricing={name: ModelPricing(Decimal(1), Decimal(2)) for name in models},
        run_token_limit=200_000,
        run_usd_limit=Decimal("0.10"),
        project_usd_limit=Decimal(10),
        max_output_tokens=4096,
        agent_models=agent_models,
    )
    return ModelSpendingGuard(policy, SQLiteSpendingLedger(str(tmp_path / "s.sqlite"), policy))


def _refusals(audit: HashChainedAuditLog) -> list[dict]:
    assert audit.verify()
    return [entry.payload for entry in audit.entries if entry.event_type == "model.refused"]


def test_unlisted_model_is_refused_and_logged_before_the_team_is_built(tmp_path) -> None:
    audit = HashChainedAuditLog()
    model = _model(UNLISTED)

    with pytest.raises(ModelNotApproved, match="not on the approved register"):
        build_deep_agent_team(
            model,
            _tools(),
            load_agent_registry(),
            _protector(),
            _spending_guard(str(tmp_path / "spend.sqlite")),
            audit=audit,
        )

    assert model.model_calls == 0
    assert model.offered_tool_names == []
    [refusal] = _refusals(audit)
    assert refusal["control"] == "GOV-01"
    assert refusal["model"] == UNLISTED
    assert refusal["approved_model"] == APPROVED


def test_approved_model_is_refused_for_an_agent_it_is_not_assigned_to(tmp_path) -> None:
    other = "claude-other-approved"
    agent_models = {"lead": APPROVED} | {name: other for name in SPECIALISTS}
    audit = HashChainedAuditLog()

    with pytest.raises(ModelNotApproved):
        build_deep_agent_team(
            _model(APPROVED),
            _tools(),
            load_agent_registry(),
            _protector(),
            _guard(tmp_path, agent_models, models=(APPROVED, other)),
            audit=audit,
        )

    [refusal] = _refusals(audit)
    assert refusal["agent"] in SPECIALISTS
    assert refusal["approved_model"] == other


def test_a_policy_without_a_model_register_refuses_every_agent(tmp_path) -> None:
    with pytest.raises(ModelNotApproved):
        build_deep_agent_team(
            _model(APPROVED), _tools(), load_agent_registry(), _protector(), _guard(tmp_path, {})
        )


def test_a_model_swapped_into_a_request_is_refused_before_the_call(tmp_path) -> None:
    audit = HashChainedAuditLog()
    middleware = ModelSpendingMiddleware(
        _spending_guard(str(tmp_path / "spend.sqlite")), _protector(), "lead", audit
    )
    request = ModelRequest(
        model=_model(UNLISTED),
        messages=[HumanMessage(content="Review this case.")],
        runtime=SimpleNamespace(context={"run_id": "run-1"}),
    )
    called = []

    def handler(_: ModelRequest) -> ModelResponse:
        called.append(True)
        return ModelResponse(result=[AIMessage(content="done")])

    with pytest.raises(ModelNotApproved):
        middleware.wrap_model_call(request, handler)
    with pytest.raises(ModelNotApproved):
        asyncio.run(middleware.awrap_model_call(request, handler))

    assert called == []
    assert [refusal["agent"] for refusal in _refusals(audit)] == ["lead", "lead"]


def test_planner_must_use_the_lead_model(tmp_path) -> None:
    audit = HashChainedAuditLog()

    with pytest.raises(ModelNotApproved):
        StructuredPlanGenerator(
            _model(UNLISTED),
            SPECIALISTS,
            _spending_guard(str(tmp_path / "spend.sqlite")),
            audit,
        )

    assert [refusal["agent"] for refusal in _refusals(audit)] == ["lead"]


def test_register_is_loaded_per_agent_from_the_approved_policy(tmp_path) -> None:
    policy_path = tmp_path / "policy.yaml"
    policy_path.write_text(
        Path("config/claude-policy.yaml")
        .read_text(encoding="utf-8")
        .replace("status: draft", "status: approved", 1),
        encoding="utf-8",
    )

    policy = SpendingPolicy.load(policy_path)

    assert policy.agent_models == {name: "claude-haiku-5-5" for name in AGENT_TOOLS}
    policy.assert_agent_model("lead", "claude-haiku-5-5")
    with pytest.raises(ModelNotApproved):
        policy.assert_agent_model("lead", "claude-opus-5-5")
    with pytest.raises(ModelNotApproved):
        policy.assert_agent_model("unknown_agent", "claude-haiku-5-5")


def test_assigned_model_must_itself_be_approved_and_priced() -> None:
    with pytest.raises(ValueError, match="assigned agent model"):
        SpendingPolicy(
            allowed_models=frozenset({APPROVED}),
            pricing={APPROVED: ModelPricing(Decimal(1), Decimal(2))},
            run_token_limit=1,
            run_usd_limit=Decimal(1),
            project_usd_limit=Decimal(1),
            max_output_tokens=1,
            agent_models={"lead": UNLISTED},
        )


def test_refusal_during_a_run_is_recorded_as_a_failure_not_a_limit(tmp_path) -> None:
    class _Agent:
        async def ainvoke(self, input_value, *, context):
            raise ModelNotApproved("Model 'x' is not on the approved register for agent 'lead'")

    class _Generator:
        async def generate(self, case_brief, *, run_id):
            return _plan()

    class _Store:
        def save(self, *args) -> None: ...

    class _Recorder:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def stop_investigation_run(self, **kwargs) -> None:
            self.calls.append(kwargs)

    recorder = _Recorder()
    with pytest.raises(ModelNotApproved):
        asyncio.run(
            run_planned_investigation(
                run_id="run-1",
                case_id="case-1",
                case_brief="Review the supplied case evidence.",
                registry=load_agent_registry(),
                protector=_protector(),
                generator=_Generator(),
                store=_Store(),
                agent=_Agent(),
                limiter=RunLimiter(RunLimits(), switch=_SwitchOn()),
                stop_recorder=recorder,
                agent_models=_agent_models(APPROVED),
            )
        )

    [call] = recorder.calls
    assert call["reason"] == "Run failed: ModelNotApproved."
    assert call["partial_work"]["outcome"] == "failed"
