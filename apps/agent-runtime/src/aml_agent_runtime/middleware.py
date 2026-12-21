import json
from collections.abc import Awaitable, Callable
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


def _assert_message_clean(message: Any, protector: PiiProtector) -> None:
    protector.assert_clean(getattr(message, "content", ""))
    for tool_call in getattr(message, "tool_calls", []):
        protector.assert_clean(tool_call.get("args", {}))


class PrivacyGuardMiddleware(AgentMiddleware):
    def __init__(self, protector: PiiProtector):
        super().__init__()
        self._protector = protector

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> ModelResponse:
        for message in request.messages:
            _assert_message_clean(message, self._protector)
        response = handler(request)
        for message in response.result:
            _assert_message_clean(message, self._protector)
        self._protector.assert_clean(response.structured_response)
        return response

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[..., Any]) -> Any:
        tool_args = request.tool_call.get("args", {})
        try:
            self._protector.assert_clean(tool_args)
        except ValueError as error:
            raise ToolException("Tool input contained unredacted personal data") from error

        result = handler(request)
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


class ToolAccessMiddleware(AgentMiddleware):
    def __init__(self, allowed_tools: frozenset[str]):
        super().__init__()
        self._allowed_tools = allowed_tools

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[..., Any]) -> Any:
        tool_name = request.tool_call.get("name")
        if tool_name not in self._allowed_tools:
            raise ToolException("Tool is not permitted for this agent role")
        return handler(request)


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
