"""AGT-06 run limits: steps, tool calls and wall-clock time for one investigation run.

Token and cost caps are enforced per model call by ``ModelSpendingGuard`` (NFR-04). This
module bounds everything else, and records completed tool results so a stopped run can
save its partial work (NFR-11).
"""

import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
)
from langchain_core.messages import ToolMessage

RunLimitName = Literal["steps", "tool_calls", "wall_clock", "tokens", "cost", "kill_switch"]

# Fixed, data-free reasons recorded when a run stops. Never record exception text here.
LIMIT_REASONS: dict[RunLimitName, str] = {
    "steps": "Run stopped: the model-step limit was reached.",
    "tool_calls": "Run stopped: the tool-call limit was reached.",
    "wall_clock": "Run stopped: the wall-clock time limit was reached.",
    "tokens": "Run stopped: the per-run token limit was reached.",
    "cost": "Run stopped: a spending limit was reached.",
    "kill_switch": "Run stopped: agent investigations were switched off.",
}


class AgentSwitch(Protocol):
    """GOV-03 kill switch, as ``aml_governance.SQLiteKillSwitch`` provides it."""

    def is_enabled(self) -> bool: ...


_MAX_RECORDED_OUTPUT_CHARS = 4000


class RunLimitExceeded(RuntimeError):
    def __init__(self, limit: RunLimitName):
        super().__init__(LIMIT_REASONS[limit])
        self.limit: RunLimitName = limit


@dataclass(frozen=True)
class RunLimits:
    """Per-run bounds. Defaults match ``config/claude-policy.yaml`` caps."""

    max_steps: int = 50
    max_tool_calls: int = 60
    max_seconds: float = 300.0

    def __post_init__(self) -> None:
        for name in ("max_steps", "max_tool_calls"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if not isinstance(self.max_seconds, int | float) or self.max_seconds <= 0:
            raise ValueError("max_seconds must be positive")

    @classmethod
    def load(cls, policy_path: str | Path) -> "RunLimits":
        with Path(policy_path).open(encoding="utf-8") as policy_file:
            raw = yaml.safe_load(policy_file)
        if not isinstance(raw, dict) or raw.get("status") != "approved":
            raise ValueError("Run-limit policy is not approved")
        caps = raw.get("caps")
        if not isinstance(caps, dict):
            raise TypeError("Run-limit policy must define caps")
        return cls(
            max_steps=caps.get("run_steps"),
            max_tool_calls=caps.get("run_tool_calls"),
            max_seconds=caps.get("run_seconds"),
        )


@dataclass
class RunUsage:
    started: float
    steps: int = 0
    tool_calls: int = 0
    completed_tools: list[dict[str, Any]] = field(default_factory=list)


class RunLimiter:
    """Shared by the lead and every specialist, so limits cover the whole run."""

    def __init__(
        self,
        limits: RunLimits,
        clock: Callable[[], float] = time.monotonic,
        switch: AgentSwitch | None = None,
    ):
        self.limits = limits
        self.switch = switch
        self._clock = clock
        self._lock = threading.Lock()
        self._runs: dict[str, RunUsage] = {}

    def start(self, run_id: str) -> None:
        with self._lock:
            if run_id in self._runs:
                raise ValueError(f"Run limits already started for run {run_id}")
            self._runs[run_id] = RunUsage(started=self._clock())

    def finish(self, run_id: str) -> RunUsage | None:
        with self._lock:
            return self._runs.pop(run_id, None)

    def remaining_seconds(self, run_id: str) -> float:
        with self._lock:
            usage = self._usage(run_id)
            return self.limits.max_seconds - (self._clock() - usage.started)

    def elapsed_seconds(self, run_id: str) -> float:
        with self._lock:
            return self._clock() - self._usage(run_id).started

    def count_step(self, run_id: str) -> None:
        with self._lock:
            usage = self._usage(run_id)
            self._check_clock(usage)
            if usage.steps >= self.limits.max_steps:
                raise RunLimitExceeded("steps")
            usage.steps += 1

    def count_tool_call(self, run_id: str) -> None:
        with self._lock:
            usage = self._usage(run_id)
            self._check_clock(usage)
            if usage.tool_calls >= self.limits.max_tool_calls:
                raise RunLimitExceeded("tool_calls")
            usage.tool_calls += 1

    def record_tool_result(self, run_id: str, tool_name: str, result: Any) -> None:
        if not isinstance(result, ToolMessage):
            return
        content = result.content if isinstance(result.content, str) else str(result.content)
        with self._lock:
            self._usage(run_id).completed_tools.append(
                {
                    "tool": tool_name,
                    "output": content[:_MAX_RECORDED_OUTPUT_CHARS],
                    "truncated": len(content) > _MAX_RECORDED_OUTPUT_CHARS,
                }
            )

    def snapshot(self, run_id: str) -> RunUsage | None:
        with self._lock:
            usage = self._runs.get(run_id)
            if usage is None:
                return None
            return RunUsage(
                started=usage.started,
                steps=usage.steps,
                tool_calls=usage.tool_calls,
                completed_tools=list(usage.completed_tools),
            )

    def _usage(self, run_id: str) -> RunUsage:
        # A graph invoked without the runner still gets limits from its first call.
        usage = self._runs.get(run_id)
        if usage is None:
            usage = self._runs[run_id] = RunUsage(started=self._clock())
        return usage

    def _check_clock(self, usage: RunUsage) -> None:
        # GOV-03: a switched-off run stops at its next step or tool call.
        if self.switch is not None and not self.switch.is_enabled():
            raise RunLimitExceeded("kill_switch")
        if self._clock() - usage.started >= self.limits.max_seconds:
            raise RunLimitExceeded("wall_clock")


def _run_id(runtime: Any) -> str:
    context = getattr(runtime, "context", None)
    run_id = context.get("run_id") if isinstance(context, Mapping) else None
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("Run context is required before a model or tool call")
    return run_id


class RunLimitMiddleware(AgentMiddleware):
    """Counts every model step and tool call before it runs; fails closed without a run ID."""

    def __init__(self, limiter: RunLimiter):
        super().__init__()
        self._limiter = limiter

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> ModelResponse:
        self._limiter.count_step(_run_id(request.runtime))
        return handler(request)

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        self._limiter.count_step(_run_id(request.runtime))
        return await handler(request)

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[..., Any]) -> Any:
        run_id = _run_id(request.runtime)
        self._limiter.count_tool_call(run_id)
        result = handler(request)
        self._limiter.record_tool_result(run_id, str(request.tool_call.get("name")), result)
        return result

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[..., Awaitable[Any]]
    ) -> Any:
        run_id = _run_id(request.runtime)
        self._limiter.count_tool_call(run_id)
        result = await handler(request)
        self._limiter.record_tool_result(run_id, str(request.tool_call.get("name")), result)
        return result
