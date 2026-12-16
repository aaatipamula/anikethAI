"""Decide when the bot should speak without being pinged.

Two pieces:

- ``ConversationTracker`` remembers, per channel, the conversation the bot is
  in: how many messages it has sent and when it last spoke. A conversation
  ends after ``timeout`` seconds of bot silence, and the bot stops replying on
  its own once it has sent ``max_replies`` messages in it.
- ``should_reply`` asks Claude Haiku 5.5 a yes/no question about whether a
  message is worth answering.
"""

import json
import logging
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass

import anthropic
from anthropic.types import MessageParam

DECISION_MODEL = "claude-haiku-5-5"
MAX_CONVERSATION_REPLIES = 10  # Bot messages per conversation before it goes quiet
CONVERSATION_TIMEOUT = 5 * 60  # Seconds of bot silence that end a conversation

logger = logging.getLogger("discord.bot")

DECISION_PROMPT = """
You decide whether a Discord bot should send a message right now. The bot is a sarcastic, chronically online regular in a group chat. You only decide; another model writes the message.

Answer true when:
- Someone is talking to or about the bot and a response is expected.
- A quick quip or remark would land.
- There is an opening for an extremely funny joke.

Answer false when:
- People are talking among themselves and the bot would be butting in.
- The message needs no answer ("ok", "lol", "thanks", a reaction to the bot's last message).
- The bot has already said enough. Exchanges should last about as long as an elevator ride: a few quips, not a long back-and-forth.

When unsure, answer false. Silence is the default.

Messages from users are prefixed with their display name; the bot's own messages are assistant turns. The final user turn ends with a note in square brackets saying why you are being asked.
"""

_DECISION_FORMAT = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {"reply": {"type": "boolean"}},
        "required": ["reply"],
        "additionalProperties": False,
    },
}


@dataclass
class Conversation:
    replies: int
    last_reply: float


class ConversationTracker:
    def __init__(
        self,
        max_replies: int = MAX_CONVERSATION_REPLIES,
        timeout: float = CONVERSATION_TIMEOUT,
    ):
        self.max_replies = max_replies
        self.timeout = timeout
        self._conversations: dict[int, Conversation] = {}

    def get(self, channel_id: int, now: float | None = None) -> Conversation | None:
        """The channel's ongoing conversation, if it hasn't timed out."""
        now = time.monotonic() if now is None else now
        convo = self._conversations.get(channel_id)
        if convo is not None and now - convo.last_reply > self.timeout:
            del self._conversations[channel_id]
            return None
        return convo

    def is_capped(self, channel_id: int, now: float | None = None) -> bool:
        convo = self.get(channel_id, now)
        return convo is not None and convo.replies >= self.max_replies

    def record_reply(self, channel_id: int, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        convo = self.get(channel_id, now)
        if convo is None:
            self._conversations[channel_id] = Conversation(1, now)
        else:
            convo.replies += 1
            convo.last_reply = now


def mentions_name(text: str, names: Iterable[str]) -> bool:
    """Whether any of ``names`` appears in ``text`` as a whole word."""
    for name in names:
        name = name.strip()
        if name and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE):
            return True
    return False


class DecisionModel:
    def __init__(self, model: str = DECISION_MODEL, max_retries: int = 1):
        self.model = model
        self.client = anthropic.Anthropic(max_retries=max_retries)

    def should_reply(self, messages: list[MessageParam], reason: str) -> bool:
        """Ask Claude whether the bot should answer the last message.

        ``reason`` says why the message is a candidate (e.g. the bot's name
        came up). Errors and unreadable answers count as "no", so a failed
        decision never makes the bot speak.
        """
        turns: list[MessageParam] = list(messages)
        note = f"[{reason}]"
        if turns and turns[-1]["role"] == "user":
            turns[-1] = {"role": "user", "content": f"{turns[-1]['content']}\n\n{note}"}
        else:
            turns.append({"role": "user", "content": note})

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=64,
                system=DECISION_PROMPT,
                messages=turns,
                thinking={"type": "disabled"},
                output_config={"effort": "low", "format": _DECISION_FORMAT},
            )
        except anthropic.APIError as err:
            logger.warning(f"Reply decision failed: {err}")
            return False

        if response.stop_reason != "end_turn":
            return False
        text = "".join(b.text for b in response.content if b.type == "text")
        try:
            return json.loads(text).get("reply") is True
        except (ValueError, AttributeError):
            logger.warning(f"Unreadable reply decision: {text!r}")
            return False
