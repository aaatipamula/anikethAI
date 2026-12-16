"""Minimal chat client for the Anthropic Messages API."""

from typing import List

import anthropic
from anthropic.types import MessageParam

DEFAULT_MODEL = "claude-haiku-5-5"


class AnthropicChat:
    def __init__(
        self,
        system: str,
        model: str = DEFAULT_MODEL,
        max_tokens: int = 1024,
        effort: str = "low",
        max_retries: int = 1,
    ):
        self.system = system
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort
        self.client = anthropic.Anthropic(max_retries=max_retries)

    def predict(self, messages: List[MessageParam]) -> str:
        """Send the conversation and return Claude's text reply."""
        response = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=self.system,
            messages=messages,
            output_config={"effort": self.effort},
        )
        return "".join(block.text for block in response.content if block.type == "text")
