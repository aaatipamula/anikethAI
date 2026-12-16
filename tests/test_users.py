import datetime as dt
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Message
from discord.ext import commands

import users
from conftest import make_text_channel, not_found, rate_limit_error
from consts import NO_TOKENS
from gambling import Card, Rank, Suit
from topicQueue import TopicQueue
from users import UserCog

COUNTING_ID = 10
STARBOARD_ID = 20
OTHER_ID = 30


@pytest.fixture
def channels():
    return {
        COUNTING_ID: make_text_channel(COUNTING_ID),
        STARBOARD_ID: make_text_channel(STARBOARD_ID),
        OTHER_ID: make_text_channel(OTHER_ID),
    }


@pytest.fixture
def bot(channels):
    bot = MagicMock()
    bot.get_channel.side_effect = lambda cid: channels.get(cid)
    bot.user.mentioned_in.return_value = False
    bot.user.name = "AnikethAI"
    bot.user.id = 999
    bot.command_prefix = "!"
    bot.is_owner = AsyncMock(return_value=False)
    return bot


@pytest.fixture
def cog(bot):
    return UserCog(
        bot,
        TopicQueue(),
        "about",
        "America/Chicago",
        starboard_channel_id=STARBOARD_ID,
        counting_channel_id=COUNTING_ID,
    )


_authors = {}


def make_author(name):
    """One mock per name, so the same name is the same author."""
    if name not in _authors:
        author = MagicMock()
        author.bot = False
        author.id = len(_authors) + 1
        author.display_name = name
        _authors[name] = author
    return _authors[name]


def make_message(channel, content, author="alice"):
    msg = MagicMock()
    msg.channel = channel
    msg.content = content
    msg.clean_content = content
    msg.author = make_author(author) if isinstance(author, str) else author
    msg.guild = None
    msg.reference = None
    msg.add_reaction = AsyncMock()
    msg.reply = AsyncMock()
    return msg


def ctx(author_id=1, name="alice"):
    c = MagicMock()
    c.author.id = author_id
    c.author.display_name = name
    c.send = AsyncMock()
    c.channel.send = AsyncMock()
    c.invoked_subcommand = None
    return c


@pytest.fixture(autouse=True)
def no_random_replies(monkeypatch):
    monkeypatch.setattr(users, "RANDOM_REPLYS", [])


class TestTimezone:
    def test_valid_timezone(self, cog):
        assert cog.timezone.zone == "America/Chicago"

    def test_invalid_timezone_falls_back_to_utc(self, bot):
        c = UserCog(bot, TopicQueue(), "about", "Not/AZone")
        assert c.timezone.zone == "UTC"

    def test_localize_naive_datetime(self, cog):
        local = cog.localize_dt(dt.datetime(2024, 7, 1, 12, 0))
        assert local.hour == 12
        assert local.utcoffset() == dt.timedelta(hours=-5)

    def test_convert_aware_datetime(self, cog):
        local = cog.localize_dt(dt.datetime(2024, 1, 1, 12, tzinfo=dt.timezone.utc))
        assert local.hour == 6

    def test_unset_channels_are_none(self, bot):
        c = UserCog(bot, TopicQueue(), "about", "UTC")
        assert c.starboard is None
        assert c.counting is None


class TestCounting:
    async def send(self, cog, channels, content, author="alice"):
        msg = make_message(channels[COUNTING_ID], content, author)
        await cog.on_message(msg)
        return msg

    async def test_correct_sequence_alternating_authors(self, cog, channels):
        for n, author in zip(range(1, 5), ["a", "b", "a", "b"]):
            msg = await self.send(cog, channels, str(n), author)
            msg.add_reaction.assert_awaited_once_with("✅")
        assert cog.counting_current_number == 5
        assert cog.counting_high_score == 5
        channels[COUNTING_ID].send.assert_not_awaited()

    async def test_expressions_count(self, cog, channels):
        await self.send(cog, channels, r"\frac{2}{2}", "a")
        msg = await self.send(cog, channels, "1+1", "b")
        msg.add_reaction.assert_awaited_once_with("✅")
        assert cog.counting_current_number == 3

    async def test_wrong_number_resets(self, cog, channels):
        await self.send(cog, channels, "1", "a")
        await self.send(cog, channels, "2", "b")
        msg = await self.send(cog, channels, "7", "a")

        msg.add_reaction.assert_awaited_once_with("❌")
        embed = channels[COUNTING_ID].send.await_args.kwargs["embed"]
        assert embed.title == "Invalid count!"
        assert embed.fields[0].value == "3"  # correct count
        assert embed.fields[1].value == "2"  # high score
        assert cog.counting_current_number == 1
        assert cog.counting_last_author is None
        assert cog.counting_high_score == 3

    async def test_double_post_resets(self, cog, channels):
        await self.send(cog, channels, "1", "a")
        msg = await self.send(cog, channels, "2", "a")

        msg.add_reaction.assert_awaited_once_with("❌")
        embed = channels[COUNTING_ID].send.await_args.kwargs["embed"]
        assert embed.title == "No double posting!"
        assert cog.counting_current_number == 1

    async def test_non_numbers_ignored(self, cog, channels):
        await self.send(cog, channels, "1", "a")
        msg = await self.send(cog, channels, "lol nice", "b")
        msg.add_reaction.assert_not_awaited()
        assert cog.counting_current_number == 2

    async def test_other_channels_ignored(self, cog, channels):
        msg = make_message(channels[OTHER_ID], "5")
        await cog.on_message(msg)
        msg.add_reaction.assert_not_awaited()
        assert cog.counting_current_number == 1

    async def test_bot_messages_ignored(self, cog, channels, bot):
        msg = make_message(channels[COUNTING_ID], "1", author=bot.user)
        await cog.on_message(msg)
        msg.add_reaction.assert_not_awaited()


class TestAiReply:
    @pytest.fixture
    def chain(self, monkeypatch):
        chain = MagicMock()
        chain.predict.return_value = "poggers"
        chain.away_calls = []

        def create(away=False):
            chain.away_calls.append(away)
            return chain

        monkeypatch.setattr(users, "create_aniketh_ai", create)
        monkeypatch.setattr(users, "build_context", AsyncMock(return_value=["context"]))
        return chain

    async def test_replies_when_mentioned(self, cog, bot, channels, chain):
        bot.user.mentioned_in.return_value = True
        cog.chat_history_limit = 7
        msg = make_message(channels[OTHER_ID], "@bot hi")
        await cog.on_message(msg)

        users.build_context.assert_awaited_once_with(bot, msg, 7)
        (context, tools), _ = chain.predict.call_args
        assert context == ["context"]
        assert [t.name for t in tools] == ["search_emojis"]
        channels[OTHER_ID].send.assert_awaited_once_with("poggers")

    async def test_expands_emoji_shortcodes(self, cog, bot, channels, chain):
        emoji = MagicMock()
        emoji.name = "cri"
        emoji.guild_id = 1
        emoji.is_usable.return_value = True
        emoji.__str__.return_value = "<a:cri:123>"
        bot.emojis = [emoji]
        bot.user.mentioned_in.return_value = True
        chain.predict.return_value = ":cri:"

        await cog.on_message(make_message(channels[OTHER_ID], "@bot rip"))
        channels[OTHER_ID].send.assert_awaited_once_with("<a:cri:123>")

    async def test_empty_reply_not_sent(self, cog, bot, channels, chain):
        bot.user.mentioned_in.return_value = True
        chain.predict.return_value = ""
        await cog.on_message(make_message(channels[OTHER_ID], "@bot hi"))
        channels[OTHER_ID].send.assert_not_awaited()

    def test_default_history_limit(self, cog):
        assert cog.chat_history_limit == 25

    async def test_rate_limit_fallback(self, cog, bot, channels, chain):
        bot.user.mentioned_in.return_value = True
        chain.predict.side_effect = rate_limit_error("no tokens")
        await cog.on_message(make_message(channels[OTHER_ID], "hi"))
        (reply,) = channels[OTHER_ID].send.await_args.args
        assert reply in NO_TOKENS

    async def test_no_reply_without_mention(self, cog, channels, chain):
        await cog.on_message(make_message(channels[OTHER_ID], "hi"))
        chain.predict.assert_not_called()
        channels[OTHER_ID].send.assert_not_awaited()

    async def test_ping_skips_decision(self, cog, bot, channels, chain):
        cog.decision_model = MagicMock()
        bot.user.mentioned_in.return_value = True
        await cog.on_message(make_message(channels[OTHER_ID], "@bot hi"))
        cog.decision_model.should_reply.assert_not_called()
        channels[OTHER_ID].send.assert_awaited_once_with("poggers")

    async def test_random_replies(self, cog, channels, monkeypatch):
        monkeypatch.setattr(users, "RANDOM_REPLYS", [("balls", "balls mentioned", 1.0)])
        monkeypatch.setattr(users, "asyncSleep", AsyncMock())
        msg = make_message(channels[OTHER_ID], "nice balls")
        await cog.on_message(msg)
        msg.reply.assert_awaited_once_with("balls mentioned", mention_author=False)


class TestAutoReply:
    @pytest.fixture
    def chain(self, monkeypatch):
        chain = MagicMock()
        chain.predict.return_value = "lmao"
        chain.away_calls = []

        def create(away=False):
            chain.away_calls.append(away)
            return chain

        monkeypatch.setattr(users, "create_aniketh_ai", create)
        monkeypatch.setattr(users, "build_context", AsyncMock(return_value=["ctx"]))
        return chain

    @pytest.fixture
    def decide(self, cog):
        cog.decision_model = MagicMock()
        cog.decision_model.should_reply.return_value = True
        return cog.decision_model.should_reply

    async def test_name_mention_asks_gate(self, cog, channels, chain, decide):
        await cog.on_message(make_message(channels[OTHER_ID], "anikethai thoughts?"))
        (context, reason), _ = decide.call_args
        assert context == ["ctx"]
        assert "name was mentioned" in reason
        channels[OTHER_ID].send.assert_awaited_once_with("lmao")
        assert cog.conversations.get(OTHER_ID).replies == 1

    async def test_gate_says_no(self, cog, channels, chain, decide):
        decide.return_value = False
        await cog.on_message(make_message(channels[OTHER_ID], "AnikethAI is mid"))
        chain.predict.assert_not_called()
        channels[OTHER_ID].send.assert_not_awaited()
        assert cog.conversations.get(OTHER_ID) is None

    async def test_extra_names(self, cog, channels, chain, decide):
        cog.bot_names = ["ani bot"]
        await cog.on_message(make_message(channels[OTHER_ID], "yo ani bot"))
        decide.assert_called_once()

    async def test_name_inside_word_ignored(self, cog, channels, chain, decide):
        await cog.on_message(make_message(channels[OTHER_ID], "notanikethai"))
        decide.assert_not_called()

    async def test_unrelated_message_ignored(self, cog, channels, chain, decide):
        await cog.on_message(make_message(channels[OTHER_ID], "anyone up"))
        decide.assert_not_called()
        users.build_context.assert_not_awaited()

    async def test_follow_up_in_conversation(self, cog, channels, chain, decide):
        cog.conversations.record_reply(OTHER_ID)
        await cog.on_message(make_message(channels[OTHER_ID], "lol true"))
        (_, reason), _ = decide.call_args
        assert "sent 1 of at most 10" in reason
        assert cog.conversations.get(OTHER_ID).replies == 2

    async def test_conversation_cap(self, cog, bot, channels, chain, decide):
        for _ in range(10):
            cog.conversations.record_reply(OTHER_ID)
        await cog.on_message(make_message(channels[OTHER_ID], "anikethai pls"))
        decide.assert_not_called()
        channels[OTHER_ID].send.assert_not_awaited()

        # Pings still get an answer
        bot.user.mentioned_in.return_value = True
        await cog.on_message(make_message(channels[OTHER_ID], "@bot hi"))
        channels[OTHER_ID].send.assert_awaited_once_with("lmao")

    async def test_reply_to_bot_always_answered(
        self, cog, bot, channels, chain, decide
    ):
        msg = make_message(channels[OTHER_ID], "no u")
        msg.reference = MagicMock()
        msg.reference.resolved = MagicMock(spec=Message)
        msg.reference.resolved.author.id = bot.user.id
        await cog.on_message(msg)
        decide.assert_not_called()
        channels[OTHER_ID].send.assert_awaited_once_with("lmao")

    async def test_away_mode_home_channel(self, cog, channels, chain, decide):
        cog.home_channel_id = OTHER_ID
        await cog.on_message(make_message(channels[OTHER_ID], "where is he"))
        decide.assert_not_called()  # Not away yet

        cog.away = True
        await cog.on_message(make_message(channels[OTHER_ID], "where is he"))
        (_, reason), _ = decide.call_args
        assert "away" in reason
        assert chain.away_calls == [True]

    async def test_away_mode_other_channels_normal(self, cog, channels, chain, decide):
        cog.home_channel_id, cog.away = STARBOARD_ID, True
        await cog.on_message(make_message(channels[OTHER_ID], "anikethai hi"))
        assert chain.away_calls == [False]

    async def test_bots_and_commands_ignored(self, cog, channels, chain, decide):
        bot_author = MagicMock(bot=True)
        await cog.on_message(make_message(channels[OTHER_ID], "anikethai", bot_author))
        await cog.on_message(make_message(channels[OTHER_ID], "!anikethai"))
        decide.assert_not_called()

    async def test_skips_while_replying(self, cog, channels, chain, decide):
        cog._replying[OTHER_ID] = 1
        await cog.on_message(make_message(channels[OTHER_ID], "anikethai"))
        decide.assert_not_called()

    async def test_rate_limit_stays_quiet(self, cog, channels, chain, decide):
        chain.predict.side_effect = rate_limit_error("no tokens")
        await cog.on_message(make_message(channels[OTHER_ID], "anikethai"))
        channels[OTHER_ID].send.assert_not_awaited()

    async def test_counter_released(self, cog, channels, chain, decide):
        decide.return_value = False
        await cog.on_message(make_message(channels[OTHER_ID], "anikethai"))
        assert cog._replying[OTHER_ID] == 0


class TestStarboard:
    @pytest.fixture(autouse=True)
    def fake_star_message(self, monkeypatch):
        monkeypatch.setattr(
            users, "star_message", lambda message, count: f"embed:{count}"
        )

    def reaction(self, channels, count, emoji="⭐", message_id=555):
        r = MagicMock()
        r.emoji = emoji
        r.count = count
        r.message.id = message_id
        r.message.channel = channels[OTHER_ID]
        return r

    async def test_posts_at_threshold(self, cog, channels, db):
        board = channels[STARBOARD_ID]
        board.send.return_value = MagicMock(id=999)
        await cog.on_reaction_add(self.reaction(channels, 3), None)
        board.send.assert_awaited_once_with(embed="embed:3")
        assert db.get_board_message_id(555) == 999

    async def test_below_threshold_does_nothing(self, cog, channels, db):
        await cog.on_reaction_add(self.reaction(channels, 2), None)
        channels[STARBOARD_ID].send.assert_not_awaited()

    async def test_above_threshold_edits(self, cog, channels, db):
        db.add_starred_message(555, 999)
        board_msg = MagicMock(edit=AsyncMock())
        channels[STARBOARD_ID].fetch_message.return_value = board_msg

        await cog.on_reaction_add(self.reaction(channels, 4), None)

        channels[STARBOARD_ID].fetch_message.assert_awaited_once_with(999)
        board_msg.edit.assert_awaited_once_with(embed="embed:4")

    async def test_other_emoji_ignored(self, cog, channels, db):
        await cog.on_reaction_add(self.reaction(channels, 3, emoji="👍"), None)
        channels[STARBOARD_ID].send.assert_not_awaited()

    async def test_reactions_in_starboard_ignored(self, cog, channels, db):
        r = self.reaction(channels, 3)
        r.message.channel = channels[STARBOARD_ID]
        await cog.on_reaction_add(r, None)
        channels[STARBOARD_ID].send.assert_not_awaited()

    async def test_no_starboard_configured(self, bot, channels, db):
        c = UserCog(bot, TopicQueue(), "about", "UTC")
        await c.on_reaction_add(self.reaction(channels, 3), None)
        await c.on_reaction_remove(self.reaction(channels, 1), None)

    async def test_remove_below_threshold_deletes(self, cog, channels, db):
        db.add_starred_message(555, 999)
        board_msg = MagicMock(delete=AsyncMock())
        channels[STARBOARD_ID].fetch_message.return_value = board_msg

        await cog.on_reaction_remove(self.reaction(channels, 2), None)

        board_msg.delete.assert_awaited_once()
        assert db.get_board_message_id(555) == 0

    async def test_remove_above_threshold_edits(self, cog, channels, db):
        db.add_starred_message(555, 999)
        board_msg = MagicMock(edit=AsyncMock())
        channels[STARBOARD_ID].fetch_message.return_value = board_msg

        await cog.on_reaction_remove(self.reaction(channels, 3), None)

        board_msg.edit.assert_awaited_once_with(embed="embed:3")

    async def test_above_threshold_without_board_message_posts(self, cog, channels, db):
        # e.g. threshold lowered after the message already had stars
        channels[STARBOARD_ID].send.return_value = MagicMock(id=999)
        await cog.on_reaction_add(self.reaction(channels, 5), None)
        channels[STARBOARD_ID].send.assert_awaited_once_with(embed="embed:5")
        channels[STARBOARD_ID].fetch_message.assert_not_awaited()
        assert db.get_board_message_id(555) == 999

    async def test_remove_on_never_starred_message(self, cog, channels, db):
        channels[STARBOARD_ID].fetch_message.side_effect = not_found()
        await cog.on_reaction_remove(self.reaction(channels, 1), None)
        await cog.on_reaction_remove(self.reaction(channels, 5), None)
        channels[STARBOARD_ID].fetch_message.assert_not_awaited()


class TestTopicCommands:
    async def test_request_lowercases(self, cog):
        c = ctx()
        await cog.request.callback(cog, c, topic="Cats")
        assert cog.topic_queue.topics == ["cats"]
        assert "cats" in c.send.await_args.kwargs["embed"].description

    async def test_list_topics(self, cog):
        cog.topic_queue.add_topic("cats")
        c = ctx()
        await cog.list_topics.callback(cog, c)
        assert "cats" in c.send.await_args.kwargs["embed"].description

    async def test_remove_combines_flags_and_indices(self, cog):
        for t in ["a", "b", "c", "d", "e"]:
            cog.topic_queue.add_topic(t)
        flags = MagicMock(span=(1, 2), topic="e")
        c = ctx()

        await cog.remove.callback(cog, c, [1, 9], flags=flags)

        error, info = c.send.await_args.kwargs["embeds"]
        assert "9 is not a valid index." in error.description
        for t in ("a", "b", "e", "c"):
            assert t in info.description
        assert cog.topic_queue.topics == ["d"]

    async def test_remove_nothing_raises(self, cog):
        flags = MagicMock(span=None, topic=None)
        with pytest.raises(commands.UserInputError):
            await cog.remove.callback(cog, ctx(), [], flags=flags)


class TestGamble:
    HAND = [
        Card(Rank.ACE, Suit.SPADES),
        Card(Rank.TWO, Suit.HEARTS),
        Card(Rank.KING, Suit.HEARTS),
        Card(Rank.FIVE, Suit.CLUBS),
    ]

    @pytest.fixture(autouse=True)
    def fixed_hand(self, monkeypatch):
        monkeypatch.setattr(users, "deal_cards", lambda n: list(self.HAND))

    def embed(self, c):
        return c.channel.send.await_args.kwargs["embed"]

    async def test_exact_card_win(self, cog, db):
        c = ctx()
        await cog.gamble.callback(cog, c, 100, "ace", "of", "spades")
        # 500 - 100 + 8 * 100
        assert db.get_user_moner(1) == 1200
        assert self.embed(c).footer.text == "Balance: 1200"

    async def test_suit_win(self, cog, db):
        await cog.gamble.callback(cog, ctx(), 100, "hearts")
        assert db.get_user_moner(1) == 600

    async def test_loss(self, cog, db):
        c = ctx()
        await cog.gamble.callback(cog, c, 100, "queen")
        assert db.get_user_moner(1) == 400
        assert self.embed(c).fields[2].name.startswith("You Lost")

    async def test_default_amount_is_50(self, cog, db):
        await cog.gamble.callback(cog, ctx(), None, "diamonds")
        assert db.get_user_moner(1) == 450

    async def test_all_in(self, cog, db):
        await cog.gamble.callback(cog, ctx(), None, "everything", "king")
        assert db.get_user_moner(1) == 2000

    async def test_requires_guess(self, cog, db):
        c = ctx()
        await cog.gamble.callback(cog, c, 100, "banana")
        assert "rank, suit, or card" in self.embed(c).description
        assert db.get_user_moner(1) == 500

    async def test_cannot_gamble_more_than_balance(self, cog, db):
        c = ctx()
        await cog.gamble.callback(cog, c, 501, "king")
        assert "more than you have" in self.embed(c).description
        assert db.get_user_moner(1) == 500

    async def test_cannot_gamble_negative(self, cog, db):
        c = ctx()
        await cog.gamble.callback(cog, c, -100, "queen")
        assert "negative" in self.embed(c).description
        assert db.get_user_moner(1) == 500


class TestBankCommands:
    async def test_bank_shows_balance(self, cog, db):
        db.get_user_moner(1)
        c = ctx()
        await cog.bank.callback(cog, c)
        assert "$500" in c.send.await_args.kwargs["embed"].description

    async def test_bank_without_account_raises(self, cog, db):
        from discord.ext.commands import CommandError

        with pytest.raises(CommandError):
            await cog.bank.callback(cog, ctx(author_id=404))

    async def test_transfer_credits_target(self, cog, db):
        db.get_user_moner(1)
        target = MagicMock(id=2, display_name="bob")
        c = ctx()
        await cog.transfer_amount.callback(cog, c, 100, target)
        assert db.get_user_moner(2) == 600
        assert "Transfered $100" in c.send.await_args.kwargs["embed"].description

    async def test_transfer_debits_sender(self, cog, db):
        db.get_user_moner(1)
        await cog.transfer_amount.callback(
            cog, ctx(), 100, MagicMock(id=2, display_name="bob")
        )
        assert db.get_user_moner(1) == 400
        assert db.get_user_moner(2) == 600

    async def test_transfer_to_self_is_noop(self, cog, db):
        db.get_user_moner(1)
        await cog.transfer_amount.callback(
            cog, ctx(), 100, MagicMock(id=1, display_name="me")
        )
        assert db.get_user_moner(1) == 500

    async def test_transfer_more_than_balance(self, cog, db):
        c = ctx()
        await cog.transfer_amount.callback(cog, c, 501, MagicMock(id=2))
        assert "more than you have" in c.send.await_args.kwargs["embed"].description
        assert db.get_user_moner(2) == 500

    async def test_transfer_negative(self, cog, db):
        c = ctx()
        await cog.transfer_amount.callback(cog, c, -5, MagicMock(id=2))
        c.channel.send.assert_awaited_once()
        assert db.get_user_moner(2) == 500

    async def test_reload_new_account(self, cog, db, monkeypatch):
        c = ctx(author_id=77)
        await cog.reload_bank.callback(cog, c)
        assert c.send.await_args.args[0].startswith("# Added $500")

    async def test_reload_ineligible(self, cog, db, monkeypatch):
        monkeypatch.setattr(users, "reload_user_account", lambda uid: 0)
        db.get_user_moner(1)
        c = ctx()
        await cog.reload_bank.callback(cog, c)
        assert "still ineligible" in c.send.await_args.args[0]
