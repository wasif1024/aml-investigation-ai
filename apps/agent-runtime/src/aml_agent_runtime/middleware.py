import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from aml_contracts.privacy import PiiProtector
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
)
from langchain_core.messages import ToolMessage
from langchain_core.tools import ToolException

from .spending import BudgetExceeded, GovernanceAuditSink, ModelSpendingGuard, model_id


def _assert_message_clean(message: Any, protector: PiiProtector) -> None:
    protector.assert_clean(getattr(message, "content", ""))
    for tool_call in getattr(message, "tool_calls", []):
        protector.assert_clean(tool_call.get("args", {}))


class PrivacyGuardMiddleware(AgentMiddleware):
    def __init__(self, protector: PiiProtector):
        super().__init__()
        self._protector = protector

    def _check_request(self, request: ModelRequest) -> None:
        for message in request.messages:
            _assert_message_clean(message, self._protector)

    def _check_response(self, response: ModelResponse) -> None:
        for message in response.result:
            _assert_message_clean(message, self._protector)
        self._protector.assert_clean(response.structured_response)

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> ModelResponse:
        self._check_request(request)
        response = handler(request)
        self._check_response(response)
        return response

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        self._check_request(request)
        response = await handler(request)
        self._check_response(response)
        return response

    def _check_tool_args(self, request: ToolCallRequest) -> None:
        tool_args = request.tool_call.get("args", {})
        try:
            self._protector.assert_clean(tool_args)
        except ValueError as error:
            raise ToolException("Tool input contained unredacted personal data") from error

    def _sanitize_tool_result(self, result: Any) -> Any:
        if not isinstance(result, ToolMessage):
            return result
        content = result.content
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError:
                safe_content = self._protector.sanitize_untrusted_text(content)
            else:
                safe_content = json.dumps(
                    self._protector.sanitize_payload(parsed),
                    sort_keys=True,
                    separators=(",", ":"),
                )
        else:
            safe_content = self._protector.sanitize_payload(content)
        return result.model_copy(update={"content": safe_content})

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[..., Any]) -> Any:
        self._check_tool_args(request)
        return self._sanitize_tool_result(handler(request))

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[..., Awaitable[Any]]
    ) -> Any:
        self._check_tool_args(request)
        return self._sanitize_tool_result(await handler(request))


class ToolAccessMiddleware(AgentMiddleware):
    def __init__(self, allowed_tools: frozenset[str]):
        super().__init__()
        self._allowed_tools = allowed_tools

    def _check(self, request: ToolCallRequest) -> None:
        if request.tool_call.get("name") not in self._allowed_tools:
            raise ToolException("Tool is not permitted for this agent role")

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[..., Any]) -> Any:
        self._check(request)
        return handler(request)

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[..., Awaitable[Any]]
    ) -> Any:
        self._check(request)
        return await handler(request)


class DelegationBoundaryMiddleware(AgentMiddleware):
    _FORBIDDEN_PAYLOAD_KEYS = frozenset(
        {
            "case_id",
            "customer_id",
            "customer_token",
            "account_id",
            "transaction_id",
            "alert_id",
            "amount_minor",
        }
    )

    def __init__(
        self,
        allowed_delegates: frozenset[str],
        protector: PiiProtector,
    ):
        super().__init__()
        self._allowed_delegates = allowed_delegates
        self._protector = protector

    def _check(self, request: ToolCallRequest) -> None:
        if request.tool_call.get("name") != "task":
            # Non-delegation lead tools are governed by ToolAccessMiddleware.
            return

        args = request.tool_call.get("args", {})
        if not isinstance(args, dict):
            raise ToolException("Delegation arguments must be a JSON object")
        unexpected = set(args) - {"subagent_type", "description"}
        if unexpected:
            raise ToolException("Delegation arguments must not contain case or evidence payloads")
        specialist = args.get("subagent_type")
        if specialist not in self._allowed_delegates:
            raise ToolException("Delegation target is not an assigned specialist")
        description = args.get("description")
        if not isinstance(description, str) or not description.strip():
            raise ToolException("Delegation requires a non-empty objective")
        if len(description) > 1000:
            raise ToolException("Delegation objective is too long")
        for key in self._FORBIDDEN_PAYLOAD_KEYS:
            if key in description.lower():
                raise ToolException(
                    "Delegation objectives must not contain evidence payload fields"
                )
        try:
            self._protector.assert_clean(description)
        except ValueError as error:
            raise ToolException(
                "Delegation objective contained unredacted personal data"
            ) from error

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[..., Any]) -> Any:
        self._check(request)
        return handler(request)

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[..., Awaitable[Any]]
    ) -> Any:
        self._check(request)
        return await handler(request)


class ModelSpendingMiddleware(AgentMiddleware):
    def __init__(
        self,
        guard: ModelSpendingGuard,
        protector: PiiProtector,
        agent_name: str,
        audit: GovernanceAuditSink | None = None,
    ):
        super().__init__()
        self._guard = guard
        self._protector = protector
        self._agent_name = agent_name
        self._audit = audit

    def _call_options(self, request: ModelRequest) -> tuple[str, list[Any], int, ModelRequest]:
        runtime = request.runtime
        context = runtime.context if runtime is not None else None
        run_id = context.get("run_id") if isinstance(context, Mapping) else None
        if not isinstance(run_id, str) or not run_id.strip():
            raise BudgetExceeded("Run context is required before a model call")
        # GOV-01 on every call, so a model swapped into a request is still refused.
        self._guard.policy.assert_agent_model(
            self._agent_name, model_id(request.model), self._audit
        )

        for message in request.messages:
            _assert_message_clean(message, self._protector)
        if request.system_message is not None:
            _assert_message_clean(request.system_message, self._protector)

        model_settings = dict(request.model_settings or {})
        configured_limit = model_settings.get("max_tokens")
        model_limit = getattr(request.model, "max_tokens", None)
        limits = [
            self._guard.policy.max_output_tokens,
            *(
                limit
                for limit in (configured_limit, model_limit)
                if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0
            ),
        ]
        max_output_tokens = min(limits)
        model_settings["max_tokens"] = max_output_tokens
        budgeted_request = request.override(model_settings=model_settings)
        messages = (
            [request.system_message] if request.system_message is not None else []
        ) + request.messages
        return run_id, messages, max_output_tokens, budgeted_request

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> ModelResponse:
        if getattr(request.model, "_is_rehearsal", False):
            return handler(request)
        run_id, messages, output_limit, budgeted_request = self._call_options(request)
        return self._guard.invoke_sync(
            run_id,
            request.model,
            messages,
            request.tools,
            output_limit,
            lambda: handler(budgeted_request),
        )

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        if getattr(request.model, "_is_rehearsal", False):
            return await handler(request)
        run_id, messages, output_limit, budgeted_request = self._call_options(request)
        return await self._guard.invoke_async(
            run_id,
            request.model,
            messages,
            request.tools,
            output_limit,
            lambda: handler(budgeted_request),
        )


class PendingReviewStopMiddleware(AgentMiddleware):
    @staticmethod
    def _assert_submission_is_only_tool_call(response: ModelResponse) -> None:
        tool_names = [
            tool_call.get("name")
            for message in response.result
            for tool_call in getattr(message, "tool_calls", ())
        ]
        if "submit_draft" in tool_names and tool_names != ["submit_draft"]:
            raise ToolException("submit_draft must be the only tool call in a model turn")

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> ModelResponse:
        response = handler(request)
        self._assert_submission_is_only_tool_call(response)
        return response

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        response = await handler(request)
        self._assert_submission_is_only_tool_call(response)
        return response
