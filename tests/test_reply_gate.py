from unittest.mock import MagicMock

import pytest
from conftest import rate_limit_error

import reply_gate
from reply_gate import ConversationTracker, DecisionModel, mentions_name


class TestConversationTracker:
    def test_starts_and_counts(self):
        t = ConversationTracker(max_replies=3, timeout=60)
        assert t.get(1, now=0) is None
        t.record_reply(1, now=0)
        t.record_reply(1, now=10)
        convo = t.get(1, now=10)
        assert (convo.replies, convo.last_reply) == (2, 10)
        assert t.get(2, now=10) is None

    def test_cap(self):
        t = ConversationTracker(max_replies=2, timeout=60)
        t.record_reply(1, now=0)
        assert not t.is_capped(1, now=0)
        t.record_reply(1, now=0)
        assert t.is_capped(1, now=0)

    def test_timeout_ends_conversation(self):
        t = ConversationTracker(max_replies=2, timeout=60)
        t.record_reply(1, now=0)
        t.record_reply(1, now=0)
        assert t.is_capped(1, now=60)
        assert not t.is_capped(1, now=61)
        t.record_reply(1, now=61)
        assert t.get(1, now=61).replies == 1


@pytest.mark.parametrize(
    "text, expected",
    [
        ("yo AnikethAI", True),
        ("anikethai, thoughts?", True),
        ("@anikethai", True),
        ("notanikethai", False),
        ("anikethais", False),
        ("nothing here", False),
    ],
)
def test_mentions_name(text, expected):
    assert mentions_name(text, ["AnikethAI", " "]) is expected


@pytest.fixture
def client(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(reply_gate.anthropic, "Anthropic", lambda **_: client)
    return client


def _answer(text, stop_reason="end_turn"):
    return MagicMock(
        stop_reason=stop_reason, content=[MagicMock(type="text", text=text)]
    )


class TestDecisionModel:
    def test_yes(self, client):
        client.messages.create.return_value = _answer('{"reply": true}')
        messages = [{"role": "user", "content": "alice: anikethai?"}]
        assert DecisionModel().should_reply(messages, "name mentioned") is True

        kwargs = client.messages.create.call_args.kwargs
        assert kwargs["model"] == "claude-haiku-5-5"
        assert kwargs["thinking"] == {"type": "disabled"}
        assert kwargs["output_config"]["effort"] == "low"
        assert kwargs["output_config"]["format"]["type"] == "json_schema"
        assert kwargs["messages"][-1]["content"] == (
            "alice: anikethai?\n\n[name mentioned]"
        )
        assert messages[0]["content"] == "alice: anikethai?"  # Not mutated

    def test_no(self, client):
        client.messages.create.return_value = _answer('{"reply": false}')
        assert not DecisionModel().should_reply([], "r")
        assert client.messages.create.call_args.kwargs["messages"] == [
            {"role": "user", "content": "[r]"}
        ]

    def test_note_after_assistant_turn(self, client):
        client.messages.create.return_value = _answer('{"reply": false}')
        DecisionModel().should_reply(
            [
                {"role": "user", "content": "a: hi"},
                {"role": "assistant", "content": "yo"},
            ],
            "r",
        )
        sent = client.messages.create.call_args.kwargs["messages"]
        assert sent[-1] == {"role": "user", "content": "[r]"}

    @pytest.mark.parametrize(
        "response",
        [
            _answer("not json"),
            _answer('["reply"]'),
            _answer('{"reply": true}', stop_reason="refusal"),
            _answer('{"reply": true', stop_reason="max_tokens"),
        ],
    )
    def test_bad_answers_mean_no(self, client, response):
        client.messages.create.return_value = response
        assert not DecisionModel().should_reply([], "r")

    def test_api_error_means_no(self, client):
        client.messages.create.side_effect = rate_limit_error("slow down")
        assert not DecisionModel().should_reply([], "r")
