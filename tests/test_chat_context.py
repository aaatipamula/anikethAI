from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Message, MessageType, Thread

import chat_context
from chat_context import (
    MAX_MESSAGE_CHARS,
    build_context,
    fetch_referenced_messages,
    to_api_messages,
)
from conftest import make_text_channel, not_found

BOT_ID = 1
GUILD_ID = 500


def author(user_id: int, name: str):
    a = MagicMock()
    a.id = user_id
    a.display_name = name
    return a


def msg(content, user_id=2, name="alice", msg_id=None, **kw):
    m = MagicMock(spec=Message)
    m.id = msg_id if msg_id is not None else id(m)
    m.type = kw.get("type", MessageType.default)
    m.content = content
    m.clean_content = content
    m.author = author(user_id, name)
    m.attachments = kw.get("attachments", [])
    m.reference = kw.get("reference")
    m.guild = kw.get("guild")
    m.channel = kw.get("channel")
    return m


@pytest.fixture
def bot():
    bot = MagicMock()
    bot.user.id = BOT_ID
    return bot


def history_channel(messages):
    """A channel whose history() yields ``messages`` newest first."""
    channel = make_text_channel(10)

    def history(limit, before):
        async def gen():
            for m in list(reversed(messages))[:limit]:
                yield m

        channel.history_args = (limit, before)
        return gen()

    channel.history = history
    return channel


class TestToApiMessages:
    def test_roles_and_names(self, bot):
        turns = to_api_messages(
            [msg("hi", name="alice"), msg("yo", user_id=BOT_ID, name="bot")],
            bot.user,
        )
        assert turns == [
            {"role": "user", "content": "alice: hi"},
            {"role": "assistant", "content": "yo"},
        ]

    def test_merges_consecutive_users_and_drops_leading_bot(self, bot):
        turns = to_api_messages(
            [
                msg("earlier", user_id=BOT_ID),
                msg("one", name="alice"),
                msg("two", name="bob", user_id=3),
            ],
            bot.user,
        )
        assert turns == [{"role": "user", "content": "alice: one\nbob: two"}]

    def test_skips_system_and_empty_messages(self, bot):
        turns = to_api_messages(
            [msg("joined", type=MessageType.new_member), msg(""), msg("real")],
            bot.user,
        )
        assert turns == [{"role": "user", "content": "alice: real"}]

    def test_attachments_and_truncation(self, bot):
        att = MagicMock()
        att.filename = "cat.png"
        (turn,) = to_api_messages(
            [msg("x" * (MAX_MESSAGE_CHARS + 50), attachments=[att])], bot.user
        )
        assert len(turn["content"]) == len("alice: ") + MAX_MESSAGE_CHARS + 1
        assert turn["content"].endswith("…")


class TestReferencedMessages:
    async def test_reply_uses_resolved_message(self, bot):
        target = msg("original", name="bob", msg_id=5)
        ref = MagicMock(message_id=5, resolved=target, channel_id=10)
        m = msg("lol", reference=ref, channel=make_text_channel(10))
        assert await fetch_referenced_messages(bot, m) == [target]

    async def test_reply_fetches_when_not_cached(self, bot):
        channel = make_text_channel(10)
        target = msg("original", msg_id=5)
        channel.fetch_message.return_value = target
        ref = MagicMock(message_id=5, resolved=None, channel_id=10)
        m = msg("lol", reference=ref, channel=channel)
        assert await fetch_referenced_messages(bot, m) == [target]
        channel.fetch_message.assert_awaited_once_with(5)

    def _guild(self, channel, can_read=True):
        guild = MagicMock()
        guild.id = GUILD_ID
        channel.permissions_for.return_value = MagicMock(
            read_messages=can_read, read_message_history=can_read
        )
        guild.get_channel_or_thread.side_effect = lambda cid: (
            channel if cid == 77 else None
        )
        return guild

    def _link(self, guild_id=GUILD_ID, channel_id=77, message_id=88):
        return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"

    async def test_follows_link_in_same_guild(self, bot):
        linked_channel = make_text_channel(77)
        target = msg("linked text", msg_id=88)
        linked_channel.fetch_message.return_value = target
        m = msg(f"look {self._link()}", guild=self._guild(linked_channel))
        assert await fetch_referenced_messages(bot, m) == [target]
        linked_channel.fetch_message.assert_awaited_once_with(88)

    async def test_follows_link_into_thread(self, bot):
        thread = MagicMock(spec=Thread)
        thread.fetch_message = AsyncMock(return_value=msg("in thread", msg_id=88))
        m = msg(self._link(), guild=self._guild(thread))
        assert len(await fetch_referenced_messages(bot, m)) == 1

    async def test_ignores_other_guild(self, bot):
        linked_channel = make_text_channel(77)
        m = msg(self._link(guild_id=999), guild=self._guild(linked_channel))
        assert await fetch_referenced_messages(bot, m) == []
        linked_channel.fetch_message.assert_not_awaited()

    async def test_ignores_channel_author_cannot_read(self, bot):
        linked_channel = make_text_channel(77)
        m = msg(self._link(), guild=self._guild(linked_channel, can_read=False))
        assert await fetch_referenced_messages(bot, m) == []
        linked_channel.fetch_message.assert_not_awaited()

    async def test_ignores_deleted_message(self, bot):
        linked_channel = make_text_channel(77)
        linked_channel.fetch_message.side_effect = not_found()
        m = msg(self._link(), guild=self._guild(linked_channel))
        assert await fetch_referenced_messages(bot, m) == []


class TestBuildContext:
    async def test_history_then_new_message(self, bot):
        past = [msg("hey all", name="bob", user_id=3), msg("sup", user_id=BOT_ID)]
        channel = history_channel(past)
        new = msg("@bot thoughts?", channel=channel)

        turns = await build_context(bot, new, limit=25)

        assert channel.history_args == (25, new)
        assert turns == [
            {"role": "user", "content": "bob: hey all"},
            {"role": "assistant", "content": "sup"},
            {"role": "user", "content": "alice: @bot thoughts?"},
        ]

    async def test_new_message_merges_into_trailing_user_turn(self, bot):
        channel = history_channel([msg("first", name="bob", user_id=3)])
        turns = await build_context(bot, msg("second", channel=channel), limit=5)
        assert turns == [{"role": "user", "content": "bob: first\nalice: second"}]

    async def test_includes_referenced_messages(self, bot, monkeypatch):
        channel = history_channel([])
        quoted = msg("hot take", name="bob", user_id=3)
        monkeypatch.setattr(
            chat_context,
            "fetch_referenced_messages",
            AsyncMock(return_value=[quoted]),
        )
        (turn,) = await build_context(bot, msg("agree?", channel=channel), limit=5)
        assert turn["content"] == (
            "(Messages referenced below)\nbob: hot take\n\nalice: agree?"
        )

    async def test_zero_limit(self, bot):
        channel = history_channel([msg("old")])
        turns = await build_context(bot, msg("new", channel=channel), limit=0)
        assert turns == [{"role": "user", "content": "alice: new"}]
