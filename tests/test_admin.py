import itertools
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import feedparser
import pytest
from discord import Embed

import admin
from admin import AdminCog, RSS_BATCH_SIZE, _embed_hash, _entry_datetime
from conftest import http_error, make_text_channel, not_found, rate_limit_error
from topicQueue import TopicQueue

LOG_CHANNEL_ID = 100
RSS_CHANNEL_ID = 500


######################
#  Fakes and helpers  #
######################


class FakeMessage:
    def __init__(self, message_id: int, embeds: list[Embed]):
        self.id = message_id
        self.embeds = list(embeds)
        self.edit = AsyncMock(side_effect=self._edit)
        self.delete = AsyncMock()

    async def _edit(self, *, embeds):
        self.embeds = list(embeds)


class FakeChannel:
    """Minimal stand-in for a TextChannel that remembers sent messages."""

    _ids = itertools.count(10_000)

    def __init__(self, channel_id: int):
        self.mock = make_text_channel(channel_id)
        self.messages: dict[int, FakeMessage] = {}
        self.mock.send.side_effect = self._send
        self.mock.fetch_message.side_effect = self._fetch

    async def _send(self, content=None, *, embed=None, embeds=None):
        msg = FakeMessage(next(self._ids), embeds or ([embed] if embed else []))
        self.messages[msg.id] = msg
        return msg

    async def _fetch(self, message_id):
        try:
            return self.messages[message_id]
        except KeyError:
            raise not_found()

    @property
    def sent(self) -> list[FakeMessage]:
        return list(self.messages.values())


def make_entry(post_id=None, title="Title", description="Body", link=None, **extra):
    data = {"title": title, "description": description}
    if post_id is not None:
        data["id"] = post_id
    if link is not None:
        data["link"] = link
    data.setdefault(
        "published_parsed", time.struct_time((2024, 5, 1, 12, 0, 0, 0, 0, 0))
    )
    data.update(extra)
    return feedparser.FeedParserDict(data)


class FakeFeeds:
    """Replaces feedparser.parse; feeds map url -> entries (newest first)."""

    def __init__(self):
        self.feeds: dict[str, list] = {}
        self.invalid: set[str] = set()
        self.calls: list[str] = []

    def __call__(self, url):
        self.calls.append(url)
        if url in self.invalid:
            return SimpleNamespace(
                bozo=1, bozo_exception=Exception("bad xml"), entries=[]
            )
        return SimpleNamespace(bozo=0, entries=list(self.feeds.get(url, [])))


FEED = "https://example.com/feed"
FEED2 = "https://example.org/rss"


@pytest.fixture
def feeds(monkeypatch):
    fake = FakeFeeds()
    monkeypatch.setattr(feedparser, "parse", fake)
    return fake


@pytest.fixture
def channels():
    return {
        LOG_CHANNEL_ID: FakeChannel(LOG_CHANNEL_ID),
        RSS_CHANNEL_ID: FakeChannel(RSS_CHANNEL_ID),
    }


@pytest.fixture
def bot(channels):
    bot = MagicMock()
    bot.get_channel.side_effect = lambda cid: (
        channels[cid].mock if cid in channels else None
    )
    bot.change_presence = AsyncMock()
    bot.is_owner = AsyncMock(return_value=False)
    return bot


@pytest.fixture
def rss_file(tmp_path):
    path = tmp_path / "rss.txt"
    path.write_text(f"{FEED}\n")
    return path


@pytest.fixture
def cog(bot, rss_file, db):
    return AdminCog(
        bot, TopicQueue(), LOG_CHANNEL_ID, str(rss_file), rss_channel_id=RSS_CHANNEL_ID
    )


@pytest.fixture
def rss(channels):
    return channels[RSS_CHANNEL_ID]


def footers(message: FakeMessage) -> list[str]:
    return [e.footer.text for e in message.embeds]


def ctx():
    c = MagicMock()
    c.send = AsyncMock()
    return c


##############
#  Helpers   #
##############


class TestEntryDatetime:
    def test_published(self):
        e = make_entry("a")
        dt = _entry_datetime(e)
        assert (dt.year, dt.month, dt.day, dt.hour) == (2024, 5, 1, 12)
        assert dt.utcoffset().total_seconds() == 0

    def test_falls_back_to_updated(self):
        e = make_entry("a", published_parsed=None)
        e["updated_parsed"] = time.struct_time((2023, 1, 2, 3, 4, 5, 0, 0, 0))
        assert _entry_datetime(e).year == 2023

    def test_missing(self):
        assert _entry_datetime(make_entry("a", published_parsed=None)) is None


class TestEmbedHash:
    def test_stable(self):
        a = Embed(title="x", description="y")
        b = Embed(title="x", description="y")
        assert _embed_hash(a) == _embed_hash(b)

    def test_changes_with_content(self):
        assert _embed_hash(Embed(title="x")) != _embed_hash(Embed(title="z"))

    def test_changes_with_image(self):
        a = Embed(title="x")
        b = Embed(title="x").set_image(url="https://img/1.png")
        assert _embed_hash(a) != _embed_hash(b)


###############
#  RSS files  #
###############


class TestRssFile:
    def test_reads_feeds_skipping_blank_lines(self, bot, tmp_path):
        path = tmp_path / "rss.txt"
        path.write_text(f"  {FEED}  \n\n{FEED2}\n\n")
        c = AdminCog(bot, TopicQueue(), LOG_CHANNEL_ID, str(path))
        assert c.rss_feeds == [FEED, FEED2]

    def test_rss_channel_defaults_to_log_channel(self, bot, rss_file):
        c = AdminCog(bot, TopicQueue(), LOG_CHANNEL_ID, str(rss_file))
        assert c.rss_channel_id == LOG_CHANNEL_ID

    def test_write_round_trip(self, cog, rss_file):
        cog.rss_feeds.append(FEED2)
        cog.write_rss_file()
        assert rss_file.read_text().split("\n") == [FEED, FEED2]

    async def test_addfeed_command_persists(self, cog, rss_file):
        c = ctx()
        await cog.add_rss_feed.callback(cog, c, FEED2)
        assert cog.rss_feeds == [FEED, FEED2]
        assert FEED2 in rss_file.read_text()
        c.send.assert_awaited_once()

    async def test_setrss_command(self, cog):
        new_channel = make_text_channel(777)
        await cog.set_rss_channel.callback(cog, ctx(), new_channel)
        assert cog.rss_channel_id == 777


##############
#  RSS sync  #
##############


class TestFetchEntries:
    async def test_oldest_first_and_ids(self, cog, feeds):
        feeds.feeds[FEED] = [make_entry("new"), make_entry("old")]
        entries, invalid = await cog.fetch_rss_entries()
        assert [pid for pid, _ in entries] == ["old", "new"]
        assert invalid == []
        assert entries[0][1].footer.text == "old"

    async def test_id_fallbacks(self, cog, feeds):
        feeds.feeds[FEED] = [
            make_entry(None, link="https://example.com/a"),
            make_entry(None),
        ]
        entries, _ = await cog.fetch_rss_entries()
        assert [pid for pid, _ in entries] == [FEED, "https://example.com/a"]

    async def test_bozo_feed_is_reported_and_skipped(self, cog, feeds):
        cog.rss_feeds.append(FEED2)
        feeds.invalid.add(FEED)
        feeds.feeds[FEED2] = [make_entry("ok")]
        entries, invalid = await cog.fetch_rss_entries()
        assert invalid == [FEED]
        assert [pid for pid, _ in entries] == ["ok"]


class TestSyncRss:
    async def test_new_posts_sent_once_in_one_message(self, cog, feeds, rss, db):
        feeds.feeds[FEED] = [make_entry("c"), make_entry("b"), make_entry("a")]

        assert await cog.sync_rss() == (3, 0, [])

        assert len(rss.sent) == 1
        msg = rss.sent[0]
        assert footers(msg) == ["a", "b", "c"]
        for pid in "abc":
            record = db.get_sent_post(pid)
            assert record.message_id == msg.id
            assert record.channel_id == RSS_CHANNEL_ID
            assert record.content_hash == _embed_hash(msg.embeds["abc".index(pid)])

    async def test_no_resend(self, cog, feeds, rss):
        feeds.feeds[FEED] = [make_entry("b"), make_entry("a")]
        await cog.sync_rss()
        assert await cog.sync_rss() == (0, 0, [])
        assert await cog.sync_rss() == (0, 0, [])
        assert rss.mock.send.await_count == 1

    async def test_only_unseen_posts_sent(self, cog, feeds, rss):
        feeds.feeds[FEED] = [make_entry("a")]
        await cog.sync_rss()
        feeds.feeds[FEED] = [make_entry("b"), make_entry("a")]
        assert await cog.sync_rss() == (1, 0, [])
        assert footers(rss.sent[-1]) == ["b"]

    async def test_batches_of_five(self, cog, feeds, rss, db):
        ids = [f"p{i:02d}" for i in range(12)]
        feeds.feeds[FEED] = [make_entry(pid) for pid in reversed(ids)]

        sent, edited, _ = await cog.sync_rss()

        assert (sent, edited) == (12, 0)
        assert [len(m.embeds) for m in rss.sent] == [5, 5, 2]
        assert RSS_BATCH_SIZE == 5
        flat = [f for m in rss.sent for f in footers(m)]
        assert flat == ids
        for msg in rss.sent:
            for pid in footers(msg):
                assert db.get_sent_post(pid).message_id == msg.id

    async def test_nothing_sent_for_empty_feed(self, cog, feeds, rss):
        assert await cog.sync_rss() == (0, 0, [])
        rss.mock.send.assert_not_awaited()

    async def test_changed_content_edits_only_matching_embed(self, cog, feeds, rss, db):
        ids = ["a", "b", "c", "d", "e"]
        feeds.feeds[FEED] = [make_entry(pid, title=pid) for pid in reversed(ids)]
        await cog.sync_rss()
        msg = rss.sent[0]
        original = [e.to_dict() for e in msg.embeds]

        feeds.feeds[FEED] = [
            make_entry(pid, title="C (updated)" if pid == "c" else pid)
            for pid in reversed(ids)
        ]
        assert await cog.sync_rss() == (0, 1, [])

        msg.edit.assert_awaited_once()
        assert footers(msg) == ids
        assert msg.embeds[2].title == "C (updated)"
        for i in (0, 1, 3, 4):
            assert msg.embeds[i].to_dict() == original[i]
        assert db.get_sent_post("c").content_hash == _embed_hash(msg.embeds[2])
        rss.mock.send.assert_awaited_once()

        # Once the new hash is stored the post is not edited again
        assert await cog.sync_rss() == (0, 0, [])
        msg.edit.assert_awaited_once()

    async def test_changed_post_in_later_batch(self, cog, feeds, rss):
        ids = [f"p{i}" for i in range(7)]
        feeds.feeds[FEED] = [make_entry(pid) for pid in reversed(ids)]
        await cog.sync_rss()
        first, second = rss.sent

        feeds.feeds[FEED] = [
            make_entry(pid, description="edited" if pid == "p6" else "Body")
            for pid in reversed(ids)
        ]
        assert await cog.sync_rss() == (0, 1, [])
        first.edit.assert_not_awaited()
        second.edit.assert_awaited_once()
        assert second.embeds[1].description == "edited"

    async def test_legacy_rows_are_baselined_without_edit(self, cog, feeds, rss, db):
        from datetime import datetime, timezone

        legacy = await rss._send(embeds=[Embed(title="old render")])
        db.add_sent_post(
            "legacy", legacy.id, RSS_CHANNEL_ID, None, datetime.now(timezone.utc)
        )
        feeds.feeds[FEED] = [make_entry("legacy", title="current render")]

        assert await cog.sync_rss() == (0, 0, [])

        legacy.edit.assert_not_awaited()
        rss.mock.send.assert_not_awaited()
        baseline = db.get_sent_post("legacy").content_hash
        assert baseline is not None

        # A later real change is edited in
        feeds.feeds[FEED] = [make_entry("legacy", title="changed")]
        assert await cog.sync_rss() == (0, 1, [])
        assert legacy.embeds[0].title == "changed"
        assert db.get_sent_post("legacy").content_hash != baseline

    async def test_record_without_channel_uses_rss_channel(self, cog, feeds, rss, db):
        from datetime import datetime, timezone

        msg = await rss._send(embeds=[Embed(title="x").set_footer(text="p")])
        db.add_sent_post("p", msg.id, None, "stale-hash", datetime.now(timezone.utc))
        feeds.feeds[FEED] = [make_entry("p", title="fresh")]

        assert await cog.sync_rss() == (0, 1, [])
        assert msg.embeds[0].title == "fresh"

    async def test_posts_never_deleted_when_feed_empties(self, cog, feeds, rss, db):
        feeds.feeds[FEED] = [make_entry("b"), make_entry("a")]
        await cog.sync_rss()
        msg = rss.sent[0]

        feeds.feeds[FEED] = []
        assert await cog.sync_rss() == (0, 0, [])

        msg.delete.assert_not_awaited()
        msg.edit.assert_not_awaited()
        assert len(msg.embeds) == 2
        assert db.get_sent_post("a") is not None
        assert db.get_sent_post("b") is not None

    async def test_dropped_post_is_not_edited_out_of_batch(self, cog, feeds, rss):
        feeds.feeds[FEED] = [make_entry("b"), make_entry("a")]
        await cog.sync_rss()
        feeds.feeds[FEED] = [make_entry("b", title="new b")]
        assert await cog.sync_rss() == (0, 1, [])
        msg = rss.sent[0]
        assert footers(msg) == ["a", "b"]
        assert msg.embeds[1].title == "new b"

    async def test_invalid_feed_reported_others_still_synced(self, cog, feeds, rss):
        cog.rss_feeds.append(FEED2)
        feeds.invalid.add(FEED)
        feeds.feeds[FEED2] = [make_entry("ok")]
        assert await cog.sync_rss() == (1, 0, [FEED])
        assert footers(rss.sent[0]) == ["ok"]

    async def test_duplicate_ids_across_feeds_deduped(self, cog, feeds, rss):
        cog.rss_feeds.append(FEED2)
        feeds.feeds[FEED] = [make_entry("shared", title="first"), make_entry("one")]
        feeds.feeds[FEED2] = [make_entry("shared", title="second"), make_entry("two")]

        sent, edited, _ = await cog.sync_rss()

        assert (sent, edited) == (3, 0)
        assert footers(rss.sent[0]) == ["one", "shared", "two"]
        assert rss.sent[0].embeds[1].title == "first"
        # The duplicate with different content must not trigger an edit either
        assert await cog.sync_rss() == (0, 0, [])

    async def test_missing_message_does_not_crash(self, cog, feeds, rss, db):
        from datetime import datetime, timezone

        db.add_sent_post(
            "gone", 987654, RSS_CHANNEL_ID, "old", datetime.now(timezone.utc)
        )
        feeds.feeds[FEED] = [make_entry("gone"), make_entry("fresh-post")]

        assert await cog.sync_rss() == (1, 0, [])
        # Hash is not updated so the edit is retried next time
        assert db.get_sent_post("gone").content_hash == "old"

    async def test_missing_channel_does_not_crash(self, cog, feeds, rss, db):
        from datetime import datetime, timezone

        db.add_sent_post("p", 1, 424242, "old", datetime.now(timezone.utc))
        feeds.feeds[FEED] = [make_entry("p")]
        assert await cog.sync_rss() == (0, 0, [])
        assert db.get_sent_post("p").content_hash == "old"


class TestEditRssPost:
    async def test_replaces_single_embed_without_matching_footer(self, cog, rss):
        msg = await rss._send(embeds=[Embed(title="legacy, no footer")])
        new = Embed(title="new").set_footer(text="p")
        assert await cog.edit_rss_post(RSS_CHANNEL_ID, msg.id, "p", new) is True
        assert [e.title for e in msg.embeds] == ["new"]

    async def test_multi_embed_message_without_match_is_left_alone(self, cog, rss):
        msg = await rss._send(
            embeds=[
                Embed(title="a").set_footer(text="a"),
                Embed(title="b").set_footer(text="b"),
            ]
        )
        new = Embed(title="z").set_footer(text="z")
        assert await cog.edit_rss_post(RSS_CHANNEL_ID, msg.id, "z", new) is False
        msg.edit.assert_not_awaited()

    async def test_edit_failure_returns_false(self, cog, rss):
        msg = await rss._send(embeds=[Embed(title="a").set_footer(text="a")])
        msg.edit.side_effect = http_error()
        new = Embed(title="b").set_footer(text="a")
        assert await cog.edit_rss_post(RSS_CHANNEL_ID, msg.id, "a", new) is False

    async def test_edit_failure_keeps_old_hash(self, cog, feeds, rss, db):
        feeds.feeds[FEED] = [make_entry("a")]
        await cog.sync_rss()
        old_hash = db.get_sent_post("a").content_hash
        rss.sent[0].edit.side_effect = http_error()

        feeds.feeds[FEED] = [make_entry("a", title="changed")]
        assert await cog.sync_rss() == (0, 0, [])
        assert db.get_sent_post("a").content_hash == old_hash

    async def test_non_text_channel(self, cog, bot):
        bot.get_channel.side_effect = lambda cid: MagicMock()  # not a TextChannel
        assert await cog.edit_rss_post(1, 2, "p", Embed()) is False


class TestRunRssUpdate:
    async def test_reports_invalid_urls(self, cog, feeds, channels):
        feeds.invalid.add(FEED)
        await cog.run_rss_update()
        (log_msg,) = channels[LOG_CHANNEL_ID].sent
        assert log_msg.embeds[0].title == "Command Error"
        assert FEED in log_msg.embeds[0].description

    async def test_no_report_when_all_valid(self, cog, feeds, channels):
        feeds.feeds[FEED] = [make_entry("a")]
        await cog.run_rss_update()
        assert channels[LOG_CHANNEL_ID].sent == []
        assert len(channels[RSS_CHANNEL_ID].sent) == 1

    async def test_attribute_error_is_reported(self, cog, monkeypatch, channels):
        async def broken():
            raise AttributeError("entry has no title")

        monkeypatch.setattr(cog, "sync_rss", broken)
        await cog.run_rss_update()
        (log_msg,) = channels[LOG_CHANNEL_ID].sent
        assert "entry has no title" in log_msg.embeds[0].description

    async def test_getrss_command(self, cog, feeds, channels):
        feeds.feeds[FEED] = [make_entry("a")]
        c = ctx()
        await cog.get_rss_now.callback(cog, c)
        assert len(channels[RSS_CHANNEL_ID].sent) == 1
        c.send.assert_awaited_once()


#####################
#  Other behaviour  #
#####################


class TestLocking:
    async def test_lock_and_unlock(self, cog):
        c = ctx()
        await cog.lock.callback(cog, c)
        assert cog.locked is True
        await cog.lock.callback(cog, c)
        assert c.send.await_args.kwargs["embed"].title == "Command Error"

        await cog.unlock.callback(cog, c)
        assert cog.locked is False
        await cog.unlock.callback(cog, c)
        assert c.send.await_args.kwargs["embed"].title == "Command Error"

    async def test_bot_check_blocks_non_owners_when_locked(self, cog, bot):
        c = ctx()
        assert await cog.bot_check(c) is True
        cog.locked = True
        assert await cog.bot_check(c) is False
        bot.is_owner.return_value = True
        assert await cog.bot_check(c) is True

    async def test_cog_check_requires_owner(self, cog, bot):
        assert await cog.cog_check(ctx()) is False
        bot.is_owner.return_value = True
        assert await cog.cog_check(ctx()) is True


class TestLoopCommands:
    @pytest.mark.parametrize("callback", ["stop_loop", "start_loop"])
    async def test_invalid_task_name(self, cog, callback):
        c = ctx()
        await getattr(cog, callback).callback(cog, c, "bogus")
        assert "not a valid task" in c.send.await_args.kwargs["embed"].description

    async def test_stop_already_stopped(self, cog):
        c = ctx()
        await cog.stop_loop.callback(cog, c, "rss")
        assert "already stopped" in c.send.await_args.kwargs["embed"].description


class TestSetStatus:
    async def test_uses_chain_output(self, cog, bot, monkeypatch):
        chain = MagicMock()
        chain.predict.return_value = "vibing rn"
        monkeypatch.setattr(admin, "create_aniketh_ai", lambda: chain)
        cog.topic_queue.add_topic("cats")

        await cog.set_status.coro(cog)

        (messages,) = chain.predict.call_args.args
        assert messages[0]["role"] == "user"
        assert "cats" in messages[0]["content"]
        assert bot.change_presence.await_args.kwargs["activity"].name == "vibing rn"
        assert cog.topic_queue.length == 0

    async def test_rate_limit_fallback(self, cog, bot, monkeypatch):
        chain = MagicMock()
        chain.predict.side_effect = rate_limit_error("slow down")
        monkeypatch.setattr(admin, "create_aniketh_ai", lambda: chain)

        await cog.set_status.coro(cog)

        activity = bot.change_presence.await_args.kwargs["activity"]
        assert activity.name == "I require sustenance 😐"


async def test_admin_starboard_configures_user_cog(cog, bot):
    from users import UserCog

    user_cog = UserCog(bot, cog.topic_queue, "about", "UTC")
    bot.get_cog.side_effect = lambda name: user_cog if name == "UserCog" else None
    channel = make_text_channel(321)

    await cog.starboard.callback(cog, ctx(), channel)
    await cog.minstars.callback(cog, ctx(), 5)

    assert user_cog._starboard_id == 321
    assert user_cog.star_threshold == 5
    assert not hasattr(cog, "starboard_id")


async def test_admin_chathistory_sets_limit(cog, bot):
    from users import UserCog

    user_cog = UserCog(bot, cog.topic_queue, "about", "UTC")
    bot.get_cog.side_effect = lambda name: user_cog if name == "UserCog" else None

    await cog.chathistory.callback(cog, ctx(), 40)
    assert user_cog.chat_history_limit == 40

    c = ctx()
    await cog.chathistory.callback(cog, c, 101)
    assert user_cog.chat_history_limit == 40
    assert "between 0 and 100" in c.send.await_args.kwargs["embed"].description


async def test_admin_away_mode(cog, bot):
    from users import UserCog

    user_cog = UserCog(bot, cog.topic_queue, "about", "UTC")
    bot.get_cog.side_effect = lambda name: user_cog if name == "UserCog" else None

    c = ctx()
    await cog.away.callback(cog, c, None)
    assert user_cog.away is False
    assert "home channel" in c.send.await_args.kwargs["embed"].description

    await cog.homechannel.callback(cog, ctx(), make_text_channel(77))
    assert user_cog.home_channel_id == 77

    await cog.away.callback(cog, ctx(), None)  # toggle
    assert user_cog.away is True
    await cog.away.callback(cog, ctx(), "on")
    assert user_cog.away is True
    await cog.away.callback(cog, ctx(), "off")
    assert user_cog.away is False

    c = ctx()
    await cog.away.callback(cog, c, "maybe")
    assert user_cog.away is False
    assert "toggle" in c.send.await_args.kwargs["embed"].description


async def test_admin_starboard_without_user_cog(cog, bot):
    bot.get_cog.side_effect = lambda name: None
    c = ctx()
    await cog.starboard.callback(cog, c, make_text_channel(321))
    assert "not loaded" in c.send.await_args.kwargs["embed"].description
