from unittest.mock import MagicMock

import pytest

import anthropic_chat
import chain
from anthropic_chat import ChatMemory
from conftest import rate_limit_error


@pytest.fixture
def client(monkeypatch):
    client = MagicMock()
    client.messages.create.return_value = MagicMock(
        content=[
            MagicMock(type="thinking"),
            MagicMock(type="text", text="poggers"),
        ]
    )
    monkeypatch.setattr(anthropic_chat.anthropic, "Anthropic", lambda **_: client)
    return client


def test_predict_sends_history_and_records_exchange(client):
    mem = ChatMemory()
    ai = chain.create_aniketh_ai(mem)
    assert ai.predict(user_message="hi") == "poggers"
    assert ai.predict(user_message="again") == "poggers"

    kwargs = client.messages.create.call_args.kwargs
    assert kwargs["model"] == "claude-haiku-5-5"
    assert "temperature" not in kwargs
    assert kwargs["system"].strip().startswith("You are Aniketh's assistant")
    assert [m["role"] for m in kwargs["messages"]] == ["user", "assistant", "user"]
    assert len(mem.messages) == 4


def test_memory_untouched_on_error(client):
    client.messages.create.side_effect = rate_limit_error("slow down")
    mem = ChatMemory()
    with pytest.raises(chain.RateLimitError):
        chain.create_aniketh_ai(mem).predict(user_message="hi")
    assert mem.messages == []


def test_memory_starts_with_user_turn():
    mem = ChatMemory(
        [
            {"role": "assistant", "content": "orphan"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "yo"},
        ]
    )
    assert mem.messages[0]["role"] == "user"
    assert len(mem.messages) == 2
