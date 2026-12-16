"""LangChain chat model backed by the Anthropic Messages API.

langchain==0.0.202 only ships a ChatAnthropic for the legacy Text Completions
API, which current Claude models don't support, so this wraps the official
``anthropic`` SDK instead.
"""

from typing import Any, Dict, List, Optional

import anthropic
from langchain.callbacks.manager import CallbackManagerForLLMRun
from langchain.chat_models.base import BaseChatModel
from langchain.schema import (
    AIMessage,
    BaseMessage,
    ChatGeneration,
    ChatResult,
    HumanMessage,
    SystemMessage,
)

DEFAULT_ANTHROPIC_MODEL = "claude-haiku-5-5"


class ChatAnthropicMessages(BaseChatModel):
    model: str = DEFAULT_ANTHROPIC_MODEL
    max_tokens: int = 1024
    effort: str = "low"
    max_retries: int = 1

    @property
    def _llm_type(self) -> str:
        return "anthropic-messages"

    @property
    def _identifying_params(self) -> Dict[str, Any]:
        return {"model": self.model, "max_tokens": self.max_tokens}

    @staticmethod
    def _convert_messages(
        messages: List[BaseMessage],
    ) -> tuple[str, List[Dict[str, str]]]:
        system_parts: List[str] = []
        converted: List[Dict[str, str]] = []
        for message in messages:
            if isinstance(message, SystemMessage):
                system_parts.append(message.content)
            elif isinstance(message, AIMessage):
                converted.append({"role": "assistant", "content": message.content})
            elif isinstance(message, HumanMessage):
                converted.append({"role": "user", "content": message.content})
            else:
                raise ValueError(f"Unsupported message type: {type(message)}")
        return "\n\n".join(system_parts), converted

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        system, converted = self._convert_messages(messages)
        client = anthropic.Anthropic(max_retries=self.max_retries)
        params: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": converted,
            "output_config": {"effort": self.effort},
        }
        if system:
            params["system"] = system
        if stop:
            params["stop_sequences"] = stop

        response = client.messages.create(**params)
        text = "".join(block.text for block in response.content if block.type == "text")
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    async def _agenerate(self, *args: Any, **kwargs: Any) -> ChatResult:
        raise NotImplementedError("Async generation is not supported")
