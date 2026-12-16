from unittest.mock import MagicMock

from langchain.memory import ConversationBufferWindowMemory

import anthropic_chat
import chain


def test_anthropic_provider(monkeypatch):
    client = MagicMock()
    client.messages.create.return_value = MagicMock(
        content=[MagicMock(type="text", text="poggers")]
    )
    monkeypatch.setattr(anthropic_chat.anthropic, "Anthropic", lambda **_: client)
    monkeypatch.setattr(chain, "CHAT_PROVIDER", "anthropic")

    mem = ConversationBufferWindowMemory(return_messages=True)
    ai = chain.create_aniketh_ai(mem)
    assert ai.predict(user_message="hi") == "poggers"
    assert ai.predict(user_message="again") == "poggers"

    kwargs = client.messages.create.call_args.kwargs
    assert kwargs["model"] == "claude-haiku-5-5"
    assert "temperature" not in kwargs
    assert kwargs["system"].strip().startswith("You are Aniketh's assistant")
    assert [m["role"] for m in kwargs["messages"]] == ["user", "assistant", "user"]
