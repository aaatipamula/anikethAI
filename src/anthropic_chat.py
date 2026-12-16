"""Minimal chat client for the Anthropic Messages API, with client-side tools."""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

import anthropic
from anthropic.types import MessageParam

DEFAULT_MODEL = "claude-haiku-5-5"


@dataclass
class ChatTool:
    name: str
    description: str
    input_schema: Dict[str, Any]
    handler: Callable[[Dict[str, Any]], str]

    def definition(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "strict": True,
        }


class AnthropicChat:
    def __init__(
        self,
        system: str,
        model: str = DEFAULT_MODEL,
        max_tokens: int = 1024,
        effort: str = "low",
        max_retries: int = 1,
        max_tool_rounds: int = 3,
    ):
        self.system = system
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort
        self.max_tool_rounds = max_tool_rounds
        self.client = anthropic.Anthropic(max_retries=max_retries)

    def predict(
        self,
        messages: List[MessageParam],
        tools: Optional[Sequence[ChatTool]] = None,
    ) -> str:
        """Send the conversation and return Claude's text reply.

        If tools are given, runs Claude's tool calls and sends back the
        results until it answers in text, for at most ``max_tool_rounds``
        rounds; the last request disallows tools so a reply always comes back.
        """
        conversation: List[MessageParam] = list(messages)
        by_name = {tool.name: tool for tool in tools or []}

        for round_ in range(self.max_tool_rounds + 1):
            params: Dict[str, Any] = {
                "model": self.model,
                "max_tokens": self.max_tokens,
                "system": self.system,
                "messages": conversation,
                "output_config": {"effort": self.effort},
            }
            if by_name:
                params["tools"] = [tool.definition() for tool in by_name.values()]
                if round_ == self.max_tool_rounds:
                    params["tool_choice"] = {"type": "none"}

            response = self.client.messages.create(**params)
            if response.stop_reason != "tool_use":
                break

            # Pass the whole turn back (thinking blocks included)
            conversation.append({"role": "assistant", "content": response.content})
            conversation.append(
                {
                    "role": "user",
                    "content": [
                        _run_tool(by_name, block)
                        for block in response.content
                        if block.type == "tool_use"
                    ],
                }
            )

        return "".join(
            block.text for block in response.content if block.type == "text"
        ).strip()


def _run_tool(by_name: Dict[str, ChatTool], block: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {"type": "tool_result", "tool_use_id": block.id}
    tool = by_name.get(block.name)
    try:
        if tool is None:
            raise ValueError(f"Unknown tool {block.name!r}")
        result["content"] = tool.handler(block.input)
    except Exception as err:  # Report to Claude instead of failing the reply
        result["content"] = f"Error: {err}"
        result["is_error"] = True
    return result
