from collections.abc import Sequence
from typing import Any

from aml_contracts.privacy import PiiProtector
from aml_contracts.tools import ALL_TOOLS
from deepagents import (
    GeneralPurposeSubagentProfile,
    HarnessProfile,
    create_deep_agent,
    register_harness_profile,
)

from .limits import RunLimiter, RunLimitMiddleware, RunLimits
from .middleware import (
    DelegationBoundaryMiddleware,
    ModelSpendingMiddleware,
    PendingReviewStopMiddleware,
    PrivacyGuardMiddleware,
    ToolAccessMiddleware,
)
from .registry import AgentRegistry
from .spending import GovernanceAuditSink, ModelSpendingGuard, RunContext, model_id

FILESYSTEM_TOOLS = frozenset(
    {"ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep", "execute"}
)
EXCLUDED_HARNESS_TOOLS = FILESYSTEM_TOOLS | {"write_todos"}
EXCLUDED_MIDDLEWARE = frozenset({"SummarizationMiddleware"})


def register_aml_harness_profile(provider: str = "anthropic") -> None:
    register_harness_profile(
        provider,
        HarnessProfile(
            excluded_tools=EXCLUDED_HARNESS_TOOLS,
            excluded_middleware=EXCLUDED_MIDDLEWARE,
            general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
        ),
    )


def expected_tool_surface(registry: AgentRegistry) -> dict[str, frozenset[str]]:
    surface = {name: agent.tools for name, agent in registry.agents.items()}
    surface["lead"] = surface["lead"] | {"task"}
    return surface


def build_deep_agent_team(
    model: Any,
    mcp_tools: Sequence[Any],
    registry: AgentRegistry,
    protector: PiiProtector,
    spending_guard: ModelSpendingGuard | None = None,
    provider: str = "anthropic",
    run_limiter: RunLimiter | None = None,
    audit: GovernanceAuditSink | None = None,
) -> Any:
    # Every agent in the team shares one limiter, so AGT-06 limits cover the whole run.
    limiter = run_limiter if run_limiter is not None else RunLimiter(RunLimits())
    if spending_guard is None and not getattr(model, "_is_rehearsal", False):
        raise ValueError("A live model requires a model spending guard")
    if spending_guard is not None and not getattr(model, "_is_rehearsal", False):
        # GOV-01: refuse an unlisted model for any agent before the graph or any API call.
        model_name = model_id(model)
        for agent_name in registry.agents:
            spending_guard.policy.assert_agent_model(agent_name, model_name, audit)
    tools_by_name = {tool.name: tool for tool in mcp_tools}
    if len(tools_by_name) != len(mcp_tools) or set(tools_by_name) != ALL_TOOLS:
        raise ValueError("MCP server must expose exactly the seven reviewed AML tools")
    register_aml_harness_profile(provider)

    subagents = []
    for name, definition in registry.agents.items():
        if name == "lead":
            continue
        subagents.append(
            {
                "name": name,
                "description": definition.prompt.description,
                "system_prompt": definition.system_prompt,
                "tools": [tools_by_name[tool] for tool in sorted(definition.tools)],
                "middleware": [
                    RunLimitMiddleware(limiter),
                    ToolAccessMiddleware(definition.tools),
                    *(
                        [ModelSpendingMiddleware(spending_guard, protector, name, audit)]
                        if spending_guard is not None
                        else []
                    ),
                    PrivacyGuardMiddleware(protector),
                ],
            }
        )

    lead = registry.agents["lead"]
    lead_tools = []
    for tool_name in sorted(lead.tools):
        tool = tools_by_name[tool_name]
        if tool_name == "submit_draft":
            # A direct-return tool ends the agent loop after the submission result.
            tool = tool.model_copy(update={"return_direct": True})
        lead_tools.append(tool)

    return create_deep_agent(
        model=model,
        tools=lead_tools,
        system_prompt=lead.system_prompt,
        subagents=subagents,
        middleware=[
            RunLimitMiddleware(limiter),
            ToolAccessMiddleware(frozenset(lead.tools | {"task"})),
            DelegationBoundaryMiddleware(
                frozenset(lead.delegates),
                protector,
            ),
            PendingReviewStopMiddleware(),
            *(
                [ModelSpendingMiddleware(spending_guard, protector, "lead", audit)]
                if spending_guard is not None
                else []
            ),
            PrivacyGuardMiddleware(protector),
        ],
        name="lead",
        context_schema=RunContext,
    )
