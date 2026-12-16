"""Minimal chat client for the Anthropic Messages API with windowed memory."""

from typing import List, Optional

import anthropic
from anthropic.types import MessageParam

DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_WINDOW = 12  # Number of user/assistant exchanges to remember


class ChatMemory:
    """Conversation history as Messages API params, capped to the last ``k`` exchanges."""

    def __init__(
        self, messages: Optional[List[MessageParam]] = None, k: int = DEFAULT_WINDOW
    ):
        self.k = k
        self.messages: List[MessageParam] = list(messages or [])
        self._trim()

    def add_exchange(self, user_message: str, ai_message: str) -> None:
        self.messages.append({"role": "user", "content": user_message})
        self.messages.append({"role": "assistant", "content": ai_message})
        self._trim()

    def _trim(self) -> None:
        self.messages = self.messages[-2 * self.k :] if self.k > 0 else []
        # The Messages API requires the conversation to start with a user turn
        while self.messages and self.messages[0]["role"] != "user":
            self.messages.pop(0)


class AnthropicChat:
    def __init__(
        self,
        system: str,
        memory: ChatMemory,
        model: str = DEFAULT_MODEL,
        max_tokens: int = 1024,
        effort: str = "low",
        max_retries: int = 1,
    ):
        self.system = system
        self.memory = memory
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort
        self.client = anthropic.Anthropic(max_retries=max_retries)

    def predict(self, user_message: str) -> str:
        """Send ``user_message`` with the remembered history and return the reply.

        Memory is only updated when the request succeeds.
        """
        response = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=self.system,
            messages=[
                *self.memory.messages,
                {"role": "user", "content": user_message},
            ],
            output_config={"effort": self.effort},
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        self.memory.add_exchange(user_message, text)
        return text
