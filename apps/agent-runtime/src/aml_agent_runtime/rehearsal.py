from collections.abc import Iterator, Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from pydantic import PrivateAttr


class ScriptedChatModel(BaseChatModel):
    """Offline chat model that consumes a fixed sequence of AI responses."""

    model: str = "scripted-rehearsal"
    _is_rehearsal: bool = True
    _responses: Iterator[AIMessage] = PrivateAttr()
    _requested_responses: list[AIMessage] = PrivateAttr()

    def __init__(self, responses: Sequence[AIMessage | str]):
        scripted = [
            response if isinstance(response, AIMessage) else AIMessage(content=response)
            for response in responses
        ]
        super().__init__()
        object.__setattr__(self, "_responses", iter(scripted))
        object.__setattr__(self, "_requested_responses", scripted)

    @property
    def _llm_type(self) -> str:
        return "scripted-rehearsal"

    def get_num_tokens_from_messages(
        self,
        messages: list[BaseMessage],
        tools: Sequence[Any] | None = None,
        **kwargs: Any,
    ) -> int:
        return 0

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Any],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> "ScriptedChatModel":
        return self

    def with_structured_output(
        self,
        schema: dict[str, Any] | type,
        *,
        include_raw: bool = False,
        **kwargs: Any,
    ) -> Any:
        def invoke_structured(_: Any) -> dict[str, Any] | Any:
            response = self._generate([])
            raw = response.generations[0].message
            if isinstance(raw, AIMessage):
                raw = raw.model_copy(
                    update={
                        "usage_metadata": {
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "total_tokens": 0,
                        }
                    }
                )
            if isinstance(schema, dict):
                import json

                parsed = json.loads(raw.content)
            else:
                parsed = schema.model_validate_json(raw.content)
            if include_raw:
                return {"raw": raw, "parsed": parsed, "parsing_error": None}
            return parsed

        return RunnableLambda(invoke_structured)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        try:
            response = next(self._responses)
        except StopIteration as error:
            raise RuntimeError("Scripted rehearsal response list is exhausted") from error
        if "usage_metadata" not in response.model_fields_set:
            response = response.model_copy(
                update={
                    "usage_metadata": {
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "total_tokens": 0,
                    }
                }
            )
        return ChatResult(generations=[ChatGeneration(message=response)])
