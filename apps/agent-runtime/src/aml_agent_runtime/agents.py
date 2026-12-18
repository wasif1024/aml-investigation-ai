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

from .middleware import PrivacyGuardMiddleware, ToolAccessMiddleware
from .registry import AgentRegistry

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
    provider: str = "anthropic",
) -> Any:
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
                    ToolAccessMiddleware(definition.tools),
                    PrivacyGuardMiddleware(protector),
                ],
            }
        )

    lead = registry.agents["lead"]
    return create_deep_agent(
        model=model,
        tools=[tools_by_name[tool] for tool in sorted(lead.tools)],
        system_prompt=lead.system_prompt,
        subagents=subagents,
        middleware=[
            ToolAccessMiddleware(frozenset(lead.tools | {"task"})),
            PrivacyGuardMiddleware(protector),
        ],
        name="lead",
    )
