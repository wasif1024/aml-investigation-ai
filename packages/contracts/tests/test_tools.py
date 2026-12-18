import pytest
from aml_contracts.tools import AGENT_TOOLS, ALL_TOOLS, WRITE_TOOLS, is_allowed


def test_the_srs_counts_hold():
    assert len(ALL_TOOLS) == 7
    assert len(AGENT_TOOLS) == 5


def test_allowlists_cover_exactly_the_seven_tools():
    assert frozenset().union(*AGENT_TOOLS.values()) == ALL_TOOLS


def test_only_the_lead_agent_can_write():
    assert {agent for agent, tools in AGENT_TOOLS.items() if tools & WRITE_TOOLS} == {"lead"}


@pytest.mark.parametrize(
    ("agent", "tool"),
    [
        ("transaction_analyst", "submit_draft"),
        ("narrative_writer", "get_case"),
        ("lead", "write_file"),
        ("general-purpose", "get_case"),
    ],
)
def test_anything_not_listed_is_refused(agent, tool):
    assert not is_allowed(agent, tool)
