import json
from datetime import datetime, timedelta, timezone

import pytest
from discord.ext.commands import CommandError
from sqlalchemy import create_engine, inspect, select, text, update
from sqlalchemy.orm import Session

import database
from anthropic_chat import ChatMemory


def _set_last_reload(user_id: int, when: datetime) -> None:
    with Session(database.engine) as session:
        session.execute(
            update(database.User)
            .where(database.User.id == user_id)
            .values(last_reload=when)
        )
        session.commit()


def _user_exists(user_id: int) -> bool:
    with Session(database.engine) as session:
        return session.get(database.User, user_id) is not None


class TestStarboard:
    def test_missing_message_returns_zero(self, db):
        assert db.get_board_message_id(123) == 0

    def test_add_and_get(self, db):
        db.add_starred_message(1, 100)
        db.add_starred_message(2, 200)
        assert db.get_board_message_id(1) == 100
        assert db.get_board_message_id(2) == 200

    def test_remove(self, db):
        db.add_starred_message(1, 100)
        db.remove_starred_message(1)
        assert db.get_board_message_id(1) == 0

    def test_remove_missing_is_noop(self, db):
        db.remove_starred_message(999)

    def test_large_discord_ids(self, db):
        big = 1_145_147_159_260_450_907
        db.add_starred_message(big, big + 1)
        assert db.get_board_message_id(big) == big + 1


class TestUserMemory:
    def test_new_user_gets_empty_memory_and_is_created(self, db):
        mem = db.get_user_mem(42)
        assert isinstance(mem, ChatMemory)
        assert mem.messages == []
        assert mem.k == database.MEM_LEN
        assert _user_exists(42)

    def test_round_trip(self, db):
        mem = db.get_user_mem(42)
        mem.add_exchange("hello", "balls")
        db.dump_user_mem(42, mem)

        assert db.get_user_mem(42).messages == [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "balls"},
        ]

    def test_memory_is_per_id(self, db):
        a = db.get_user_mem(1)
        a.add_exchange("in channel one", "ok")
        db.dump_user_mem(1, a)
        assert db.get_user_mem(2).messages == []

    def test_window_limits_context(self, db):
        mem = db.get_user_mem(7)
        for i in range(database.MEM_LEN + 5):
            mem.add_exchange(f"q{i}", f"a{i}")
        db.dump_user_mem(7, mem)

        history = db.get_user_mem(7).messages
        assert len(history) == database.MEM_LEN * 2
        assert history[0] == {"role": "user", "content": "q5"}
        assert history[-1]["content"] == f"a{database.MEM_LEN + 4}"

    def test_loads_legacy_langchain_format(self, db):
        db.get_user_mem(9)
        legacy = [
            {"type": "human", "data": {"content": "hi", "additional_kwargs": {}}},
            {"type": "ai", "data": {"content": "poggers", "additional_kwargs": {}}},
        ]
        with Session(database.engine) as session:
            session.execute(
                update(database.User)
                .where(database.User.id == 9)
                .values(memory=json.dumps(legacy))
            )
            session.commit()

        assert db.get_user_mem(9).messages == [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "poggers"},
        ]

    def test_legacy_empty_dict_default(self, db):
        db.get_user_mem(10)
        with Session(database.engine) as session:
            session.execute(
                update(database.User).where(database.User.id == 10).values(memory="{}")
            )
            session.commit()
        assert db.get_user_mem(10).messages == []

    def test_dump_for_unknown_user_is_noop(self, db):
        mem = ChatMemory()
        mem.add_exchange("x", "y")
        db.dump_user_mem(555, mem)
        assert not _user_exists(555)


class TestBanking:
    def test_new_user_has_default_moners(self, db):
        assert db.get_user_moner(1) == database.DEFAULT_MONERS
        assert _user_exists(1)

    def test_update_and_get(self, db):
        db.get_user_moner(1)
        db.update_user_moner(1, 1234)
        assert db.get_user_moner(1) == 1234

    def test_update_unknown_user_is_noop(self, db):
        db.update_user_moner(99, 10)
        assert not _user_exists(99)

    def test_leaderboard_sorted_and_limited(self, db):
        for uid in range(1, 13):
            db.get_user_moner(uid)
            db.update_user_moner(uid, uid * 100)

        board = db.get_all_user_moner()
        assert len(board) == 10
        assert [row[0] for row in board] == list(range(12, 2, -1))
        assert board[0][1] == 1200

    def test_bank_info(self, db):
        db.get_user_moner(5)
        last_reload, moners = db.get_user_bank_info(5)
        assert moners == database.DEFAULT_MONERS
        assert isinstance(last_reload, datetime)

    def test_bank_info_missing_user(self, db):
        with pytest.raises(CommandError, match="does not have a bank account"):
            db.get_user_bank_info(404)

    def test_reload_creates_new_user(self, db):
        assert db.reload_user_account(10) == database.DEFAULT_MONERS
        assert db.get_user_moner(10) == database.DEFAULT_MONERS


class TestReloadRule:
    """The 24h reload rule on SQLite, which stores datetimes without tzinfo."""

    def test_existing_user_on_sqlite(self, db):
        db.get_user_moner(10)
        assert db.reload_user_account(10) == 0

    def test_not_eligible_within_24h(self, db):
        db.get_user_moner(1)
        _set_last_reload(1, datetime.now(tz=timezone.utc) - timedelta(hours=23))
        assert db.reload_user_account(1) == 0
        assert db.get_user_moner(1) == database.DEFAULT_MONERS

    def test_reload_after_24h_adds_half_default(self, db):
        db.get_user_moner(1)
        db.update_user_moner(1, 20)
        before = datetime.now(tz=timezone.utc) - timedelta(days=1, minutes=1)
        _set_last_reload(1, before)

        assert db.reload_user_account(1) == database.DEFAULT_MONERS // 2
        last_reload, moners = db.get_user_bank_info(1)
        assert moners == 20 + database.DEFAULT_MONERS // 2
        assert last_reload.replace(tzinfo=timezone.utc) > before + timedelta(days=1)

    def test_cannot_reload_twice(self, db):
        db.get_user_moner(1)
        _set_last_reload(1, datetime.now(tz=timezone.utc) - timedelta(days=2))
        assert db.reload_user_account(1) == database.DEFAULT_MONERS // 2
        assert db.reload_user_account(1) == 0
        assert db.get_user_moner(1) == database.DEFAULT_MONERS * 3 // 2

    def test_naive_values_treated_as_utc(self, db):
        db.get_user_moner(1)
        naive = datetime.now(tz=timezone.utc).replace(tzinfo=None)
        _set_last_reload(1, naive - timedelta(hours=1))
        assert db.reload_user_account(1) == 0


class TestSentPosts:
    def test_missing(self, db):
        assert db.get_sent_post("nope") is None

    def test_add_and_get(self, db):
        sent_at = datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        db.add_sent_post("post-1", 111, 222, "hash", sent_at)

        post = db.get_sent_post("post-1")
        assert post is not None
        assert post.id == "post-1"
        assert post.message_id == 111
        assert post.channel_id == 222
        assert post.content_hash == "hash"
        assert post.sent_at.replace(tzinfo=None) == sent_at.replace(tzinfo=None)

    def test_returned_post_is_detached_and_usable(self, db):
        db.add_sent_post("p", 1, 2, "h", datetime.now(timezone.utc))
        post = db.get_sent_post("p")
        # Accessing attributes after the session closed must not raise
        assert post.content_hash == "h"

    def test_update_hash(self, db):
        db.add_sent_post("p", 1, 2, "old", datetime.now(timezone.utc))
        db.update_sent_post_hash("p", "new")
        assert db.get_sent_post("p").content_hash == "new"

    def test_update_hash_only_touches_matching_post(self, db):
        now = datetime.now(timezone.utc)
        db.add_sent_post("a", 1, 2, "ha", now)
        db.add_sent_post("b", 3, 2, "hb", now)
        db.update_sent_post_hash("a", "changed")
        assert db.get_sent_post("b").content_hash == "hb"

    def test_url_post_ids(self, db):
        url = "https://example.com/posts/1?ref=rss#frag"
        db.add_sent_post(url, 1, 2, "h", datetime.now(timezone.utc))
        assert db.get_sent_post(url).message_id == 1


class TestMigrateDb:
    def _legacy_engine(self, tmp_path):
        engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE SentPosts ("
                    "id TEXT PRIMARY KEY, message_id BIGINT, sent_at DATETIME)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO SentPosts (id, message_id, sent_at) "
                    "VALUES ('old-post', 77, '2024-01-01 00:00:00')"
                )
            )
        return engine

    def test_creates_all_tables(self, tmp_path, monkeypatch):
        engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
        monkeypatch.setattr(database, "engine", engine)
        database.migrate_db()
        tables = set(inspect(engine).get_table_names())
        assert {"Users", "StarredMessages", "SentPosts"} <= tables

    def test_adds_columns_to_legacy_table(self, tmp_path, monkeypatch):
        engine = self._legacy_engine(tmp_path)
        monkeypatch.setattr(database, "engine", engine)

        database.migrate_db()

        columns = {c["name"] for c in inspect(engine).get_columns("SentPosts")}
        assert {"id", "message_id", "sent_at", "channel_id", "content_hash"} <= columns

        post = database.get_sent_post("old-post")
        assert post.message_id == 77
        assert post.channel_id is None
        assert post.content_hash is None

    def test_legacy_rows_usable_after_migration(self, tmp_path, monkeypatch):
        engine = self._legacy_engine(tmp_path)
        monkeypatch.setattr(database, "engine", engine)
        database.migrate_db()

        database.update_sent_post_hash("old-post", "baseline")
        database.add_sent_post("new-post", 1, 2, "h", datetime.now(timezone.utc))
        assert database.get_sent_post("old-post").content_hash == "baseline"
        assert database.get_sent_post("new-post").channel_id == 2

    def test_idempotent(self, tmp_path, monkeypatch):
        engine = self._legacy_engine(tmp_path)
        monkeypatch.setattr(database, "engine", engine)

        database.migrate_db()
        database.migrate_db()
        database.migrate_db()

        names = [c["name"] for c in inspect(engine).get_columns("SentPosts")]
        assert names.count("channel_id") == 1
        assert names.count("content_hash") == 1
        with Session(engine) as session:
            count = len(session.execute(select(database.SentPost.id)).all())
        assert count == 1

    def test_idempotent_on_fresh_db(self, db):
        db.migrate_db()
        db.add_sent_post("x", 1, 2, "h", datetime.now(timezone.utc))
        db.migrate_db()
        assert db.get_sent_post("x") is not None
