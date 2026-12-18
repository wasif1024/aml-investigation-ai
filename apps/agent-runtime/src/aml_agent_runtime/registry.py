import hashlib
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml
from aml_contracts.tools import AGENT_TOOLS

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n(.*)\Z", re.DOTALL)


@dataclass(frozen=True)
class VersionedText:
    name: str
    version: int
    status: str
    description: str
    content: str
    content_hash: str


@dataclass(frozen=True)
class AgentDefinition:
    name: str
    tools: frozenset[str]
    delegates: tuple[str, ...]
    prompt: VersionedText
    skills: tuple[VersionedText, ...]

    @property
    def system_prompt(self) -> str:
        sections = [self.prompt.content]
        sections.extend(
            f"## Approved skill: {skill.name}\n{skill.content}" for skill in self.skills
        )
        return "\n\n".join(sections)

    @property
    def pins(self) -> dict[str, str]:
        pins = {f"prompt:{self.name}": f"{self.prompt.version}:{self.prompt.content_hash}"}
        pins.update(
            {
                f"skill:{skill.name}": f"{skill.version}:{skill.content_hash}"
                for skill in self.skills
            }
        )
        return pins


@dataclass(frozen=True)
class AgentRegistry:
    agents: Mapping[str, AgentDefinition]
    pins: Mapping[str, str]


def _read_versioned_text(path: Path, expected_name: str) -> VersionedText:
    match = _FRONTMATTER.fullmatch(path.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"{path} must have YAML frontmatter")
    metadata = yaml.safe_load(match.group(1))
    if not isinstance(metadata, dict):
        raise TypeError(f"{path} frontmatter must be a mapping")
    name = metadata.get("name")
    version = metadata.get("version")
    status = metadata.get("status")
    description = metadata.get("description", "")
    content = match.group(2).strip()
    if name != expected_name:
        raise ValueError(f"{path} declares unexpected name {name!r}")
    if not isinstance(version, int) or version < 1:
        raise ValueError(f"{path} must have a positive integer version")
    if status != "approved":
        raise ValueError(f"{path} is not approved")
    if not content:
        raise ValueError(f"{path} has no instructions")
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return VersionedText(name, version, status, str(description), content, digest)


def _safe_path(root: Path, relative: str) -> Path:
    resolved_root = root.resolve()
    resolved_path = (root / relative).resolve()
    if not resolved_path.is_relative_to(resolved_root):
        raise ValueError("Agent registry paths must stay inside the repository")
    return resolved_path


def _default_root() -> Path:
    configured_root = os.environ.get("AML_AGENT_CONFIG_ROOT")
    if configured_root:
        return Path(configured_root).resolve()
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "config/agents.yaml").is_file() and (candidate / "skills").is_dir():
            return candidate
    raise FileNotFoundError(
        "Agent prompt and skill files were not found; configure AML_AGENT_CONFIG_ROOT"
    )


def load_agent_registry(root: Path | None = None) -> AgentRegistry:
    root = root or _default_root()
    config_path = _safe_path(root, "config/agents.yaml")
    document: Any = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("version") != 1:
        raise ValueError("Unsupported or malformed agent registry")
    raw_agents = document.get("agents")
    if not isinstance(raw_agents, dict) or set(raw_agents) != set(AGENT_TOOLS):
        raise ValueError("Agent registry must define exactly the five approved AML roles")

    loaded: dict[str, AgentDefinition] = {}
    for name, raw_definition in raw_agents.items():
        if not isinstance(raw_definition, dict):
            raise TypeError(f"Agent {name} definition must be a mapping")
        tool_names = raw_definition.get("tools")
        if not isinstance(tool_names, list) or any(
            not isinstance(tool, str) for tool in tool_names
        ):
            raise TypeError(f"Agent {name} tools must be a list of names")
        if len(tool_names) != len(set(tool_names)):
            raise ValueError(f"Agent {name} tools must not contain duplicates")
        tools = frozenset(tool_names)
        if tools != AGENT_TOOLS[name]:
            raise ValueError(f"Agent {name} tool list does not match the reviewed allowlist")
        prompt_ref = raw_definition.get("prompt")
        if not isinstance(prompt_ref, str) or not prompt_ref:
            raise TypeError(f"Agent {name} prompt path must be a non-empty string")
        prompt_path = _safe_path(root, prompt_ref)
        prompt = _read_versioned_text(prompt_path, name)
        skill_names = raw_definition.get("skills", ())
        if (
            not isinstance(skill_names, list)
            or any(not isinstance(skill, str) for skill in skill_names)
            or len(skill_names) != len(set(skill_names))
        ):
            raise ValueError(f"Agent {name} skills must be a unique list of names")
        skills = tuple(
            _read_versioned_text(_safe_path(root, f"skills/{skill_name}/SKILL.md"), str(skill_name))
            for skill_name in skill_names
        )
        delegate_names = raw_definition.get("delegates", [])
        if (
            not isinstance(delegate_names, list)
            or any(not isinstance(delegate, str) for delegate in delegate_names)
            or len(delegate_names) != len(set(delegate_names))
        ):
            raise ValueError(f"Agent {name} delegates must be a unique list of names")
        delegates = tuple(delegate_names)
        loaded[name] = AgentDefinition(name, tools, delegates, prompt, skills)

    expected_delegates = {
        "transaction_analyst",
        "customer_profile_analyst",
        "network_analyst",
        "narrative_writer",
    }
    if set(loaded["lead"].delegates) != expected_delegates:
        raise ValueError("The lead may delegate only to the four named specialist agents")
    if any(agent.delegates for name, agent in loaded.items() if name != "lead"):
        raise ValueError("Specialist agents cannot delegate")

    pins = {pin_name: pin for agent in loaded.values() for pin_name, pin in agent.pins.items()}
    return AgentRegistry(MappingProxyType(loaded), MappingProxyType(pins))
