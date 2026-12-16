"""Build Claude conversation context from a Discord channel's recent messages."""

import re
from typing import Iterable, List, Optional

from anthropic.types import MessageParam
from discord import (
    ClientUser,
    DeletedReferencedMessage,
    Forbidden,
    HTTPException,
    Message,
    MessageType,
    NotFound,
    Thread,
)
from discord.abc import GuildChannel
from discord.ext import commands

DEFAULT_HISTORY_LIMIT = 25
MAX_HISTORY_LIMIT = 100  # One Discord history request
MAX_MESSAGE_CHARS = 500  # Keeps one long paste from eating the context
MAX_LINKED_MESSAGES = 5

MESSAGE_LINK_RE = re.compile(
    r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)"
)
_CHAT_TYPES = (MessageType.default, MessageType.reply)


def message_text(message: Message) -> str:
    """A message's readable text, with attachments noted and long text cut."""
    parts = [message.clean_content.strip()]
    parts += [f"[attachment: {a.filename}]" for a in message.attachments]
    text = " ".join(p for p in parts if p)
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[:MAX_MESSAGE_CHARS] + "…"
    return text


def format_user_message(message: Message) -> str:
    return f"{message.author.display_name}: {message_text(message)}"


def to_api_messages(
    history: Iterable[Message], bot_user: Optional[ClientUser]
) -> List[MessageParam]:
    """Convert oldest-first Discord messages to Messages API turns.

    The bot's own messages become assistant turns; everyone else's become user
    turns prefixed with the author's name. Consecutive turns from the same
    role are merged, and leading assistant turns are dropped since the
    conversation must start with a user turn.
    """
    turns: List[MessageParam] = []
    for message in history:
        if message.type not in _CHAT_TYPES or not message_text(message):
            continue
        if bot_user is not None and message.author.id == bot_user.id:
            role, content = "assistant", message_text(message)
        else:
            role, content = "user", format_user_message(message)

        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] = f"{turns[-1]['content']}\n{content}"
        elif turns or role == "user":
            turns.append({"role": role, "content": content})
    return turns


def _can_read(channel, member) -> bool:
    if not isinstance(channel, (GuildChannel, Thread)):
        return False
    perms = channel.permissions_for(member)
    return perms.read_messages and perms.read_message_history


async def fetch_referenced_messages(
    bot: commands.Bot, message: Message
) -> List[Message]:
    """Messages the given message replies to or links to.

    Links are only followed within the same server, to channels the author
    of ``message`` can read, so the bot never quotes messages they can't see.
    """
    found: List[Message] = []

    ref = message.reference
    if ref is not None and ref.message_id is not None:
        resolved = ref.resolved
        if isinstance(resolved, Message):
            found.append(resolved)
        elif not isinstance(resolved, DeletedReferencedMessage) and (
            ref.channel_id == message.channel.id
        ):
            try:
                found.append(await message.channel.fetch_message(ref.message_id))
            except (NotFound, Forbidden, HTTPException):
                pass

    if message.guild is not None:
        links = MESSAGE_LINK_RE.findall(message.content)[:MAX_LINKED_MESSAGES]
        for guild_id, channel_id, message_id in links:
            if int(guild_id) != message.guild.id:
                continue
            channel = message.guild.get_channel_or_thread(int(channel_id))
            if channel is None or not _can_read(channel, message.author):
                continue
            try:
                found.append(await channel.fetch_message(int(message_id)))
            except (NotFound, Forbidden, HTTPException):
                continue

    unique = {m.id: m for m in found if m.id != message.id}
    return list(unique.values())


async def build_context(
    bot: commands.Bot, message: Message, limit: int = DEFAULT_HISTORY_LIMIT
) -> List[MessageParam]:
    """Recent channel history plus ``message`` (and anything it references)."""
    history = [m async for m in message.channel.history(limit=limit, before=message)]
    history.reverse()  # history() returns newest first

    final = format_user_message(message)
    referenced = await fetch_referenced_messages(bot, message)
    if referenced:
        quoted = "\n".join(format_user_message(m) for m in referenced)
        final = f"(Messages referenced below)\n{quoted}\n\n{final}"

    turns = to_api_messages(history, bot.user)
    if turns and turns[-1]["role"] == "user":
        turns[-1]["content"] = f"{turns[-1]['content']}\n{final}"
    else:
        turns.append({"role": "user", "content": final})
    return turns
