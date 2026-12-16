from unittest.mock import MagicMock

import pytest

import anthropic_chat
import chain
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


def test_predict_sends_messages(client):
    messages = [{"role": "user", "content": "alice: hi"}]
    assert chain.create_aniketh_ai().predict(messages) == "poggers"

    kwargs = client.messages.create.call_args.kwargs
    assert kwargs["model"] == "claude-haiku-5-5"
    assert "temperature" not in kwargs
    assert kwargs["system"].strip().startswith("You are Aniketh's assistant")
    assert kwargs["messages"] == messages


def test_rate_limit_propagates(client):
    client.messages.create.side_effect = rate_limit_error("slow down")
    with pytest.raises(chain.RateLimitError):
        chain.create_aniketh_ai().predict([{"role": "user", "content": "hi"}])
