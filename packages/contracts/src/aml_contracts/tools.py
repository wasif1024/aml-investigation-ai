"""The MCP tools and which agent may call each one (SRS 5.1 and 5.2)."""

from types import MappingProxyType

READ_TOOLS = frozenset(
    {
        "get_case",
        "get_transactions",
        "explain_rule_hit",
        "get_customer_profile",
        "get_counterparty_graph",
        "search_prior_cases",
    }
)
WRITE_TOOLS = frozenset({"submit_draft"})
ALL_TOOLS = READ_TOOLS | WRITE_TOOLS

AGENT_TOOLS = MappingProxyType(
    {
        "lead": frozenset({"get_case", "submit_draft"}),
        "transaction_analyst": frozenset({"get_transactions", "explain_rule_hit"}),
        "customer_profile_analyst": frozenset({"get_customer_profile"}),
        "network_analyst": frozenset({"get_counterparty_graph", "search_prior_cases"}),
        "narrative_writer": frozenset(),
    }
)


def is_allowed(agent: str, tool: str) -> bool:
    """Deny by default: an unknown agent or tool is refused."""
    return tool in AGENT_TOOLS.get(agent, frozenset())
