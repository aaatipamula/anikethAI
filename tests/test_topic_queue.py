import random

import pytest

from topicQueue import (
    EmptyQueue,
    FullQueue,
    IndexError as QueueIndexError,
    InQueue,
    LengthError,
    OutQueue,
    QueueError,
    TopicQueue,
)


def test_errors_are_command_errors():
    from discord.ext.commands import CommandError

    for err in (EmptyQueue, FullQueue, InQueue, OutQueue, LengthError, QueueIndexError):
        assert issubclass(err, QueueError)
    assert issubclass(QueueError, CommandError)


class TestBasics:
    def test_empty_queue(self):
        q = TopicQueue()
        assert q.length == 0
        with pytest.raises(EmptyQueue):
            q.topics

    def test_preload(self):
        q = TopicQueue(["a", "b"])
        assert q.length == 2
        assert q.topics == ["a", "b"]

    def test_instances_do_not_share_state(self):
        a, b = TopicQueue(), TopicQueue()
        a.add_topic("x")
        assert b.length == 0

    @pytest.mark.parametrize(
        "index, valid", [(0, False), (1, True), (3, True), (4, False), (-1, False)]
    )
    def test_valid_index_is_one_based(self, index, valid):
        assert TopicQueue(["a", "b", "c"]).valid_index(index) is valid


class TestAdd:
    def test_add(self):
        q = TopicQueue()
        q.add_topic("cats")
        assert q.topics == ["cats"]

    def test_duplicate_rejected(self):
        q = TopicQueue(["cats"])
        with pytest.raises(InQueue):
            q.add_topic("cats")

    def test_50_chars_allowed(self):
        q = TopicQueue()
        q.add_topic("x" * 50)
        assert q.length == 1

    def test_over_50_chars_rejected(self):
        q = TopicQueue()
        with pytest.raises(LengthError):
            q.add_topic("x" * 51)
        assert q.length == 0

    def test_full_queue_rejected(self):
        q = TopicQueue([f"t{i}" for i in range(31)])
        with pytest.raises(FullQueue):
            q.add_topic("one more")

    @pytest.mark.xfail(
        strict=True,
        reason="BUG: add_topic checks `len > 30`, so a 31st topic is accepted "
        "even though the queue is documented as max 30.",
    )
    def test_max_30_topics(self):
        q = TopicQueue([f"t{i}" for i in range(30)])
        with pytest.raises(FullQueue):
            q.add_topic("thirty-first")


class TestRemove:
    def test_remove_topics_by_index(self):
        q = TopicQueue(["a", "b", "c", "d"])
        removed, errors = q.remove_topics([1, 3])
        assert removed == ["a", "c"]
        assert errors == []
        assert q.topics == ["b", "d"]

    def test_remove_topics_indices_refer_to_original_positions(self):
        q = TopicQueue(["a", "b", "c"])
        removed, _ = q.remove_topics([2, 3])
        assert removed == ["b", "c"]
        assert q.topics == ["a"]

    def test_remove_topics_reports_invalid(self):
        q = TopicQueue(["a", "b"])
        removed, errors = q.remove_topics([0, 2, 5])
        assert removed == ["b"]
        assert errors == ["0 is not a valid index.", "5 is not a valid index."]
        assert q.topics == ["a"]

    def test_remove_range_inclusive(self):
        q = TopicQueue(["a", "b", "c", "d", "e"])
        assert q.remove_range(2, 4) == ["b", "c", "d"]
        assert q.topics == ["a", "e"]

    def test_remove_range_single(self):
        q = TopicQueue(["a", "b"])
        assert q.remove_range(1, 1) == ["a"]
        assert q.topics == ["b"]

    def test_remove_range_invalid_end(self):
        q = TopicQueue(["a", "b"])
        with pytest.raises(QueueIndexError, match="5 is not a valid index"):
            q.remove_range(1, 5)
        assert q.topics == ["a", "b"]

    def test_remove_range_invalid_start(self):
        q = TopicQueue(["a", "b"])
        with pytest.raises(QueueIndexError, match="0 is not a valid index"):
            q.remove_range(0, 2)

    def test_remove_topic_name(self):
        q = TopicQueue(["a", "b"])
        assert q.remove_topic_name("a") == "a"
        assert q.topics == ["b"]

    def test_remove_missing_topic_name(self):
        with pytest.raises(OutQueue):
            TopicQueue(["a"]).remove_topic_name("z")

    def test_remove_too_long_topic_name(self):
        with pytest.raises(LengthError):
            TopicQueue(["a"]).remove_topic_name("x" * 51)


class TestPickTopic:
    def test_pick_removes_topic(self):
        q = TopicQueue(["only"])
        assert q.pick_topic() == "only"
        assert q.length == 0

    def test_pick_is_random_member(self, monkeypatch):
        import topicQueue

        monkeypatch.setattr(topicQueue, "choice", lambda seq: seq[-1])
        q = TopicQueue(["a", "b", "c"])
        assert q.pick_topic() == "c"
        assert q.topics == ["a", "b"]

    def test_pick_drains_queue_without_repeats(self):
        random.seed(0)
        topics = ["a", "b", "c", "d"]
        q = TopicQueue(list(topics))
        picked = [q.pick_topic() for _ in topics]
        assert sorted(picked) == topics

    def test_fallback_when_empty(self):
        assert TopicQueue().pick_topic() == "something you are interested in"
