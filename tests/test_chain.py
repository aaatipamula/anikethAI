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


def _response(stop_reason, *blocks):
    return MagicMock(stop_reason=stop_reason, content=list(blocks))


def _text(text):
    return MagicMock(type="text", text=text)


def _tool_use(name, tool_input, tool_id="tu_1"):
    block = MagicMock(type="tool_use", input=tool_input, id=tool_id)
    block.name = name
    return block


def _echo_tool(calls):
    def handler(tool_input):
        calls.append(tool_input)
        return f"found {tool_input['query']}"

    return anthropic_chat.ChatTool(
        name="search_emojis",
        description="d",
        input_schema={"type": "object"},
        handler=handler,
    )


def test_runs_tool_then_returns_text(client):
    call = _tool_use("search_emojis", {"query": "cry"})
    client.messages.create.side_effect = [
        _response("tool_use", call),
        _response("end_turn", _text(":cri:")),
    ]
    calls = []
    reply = chain.create_aniketh_ai().predict(
        [{"role": "user", "content": "alice: rip"}], [_echo_tool(calls)]
    )

    assert reply == ":cri:"
    assert calls == [{"query": "cry"}]
    second = client.messages.create.call_args_list[1].kwargs
    assert second["tools"][0]["name"] == "search_emojis"
    assert "tool_choice" not in second
    assistant, results = second["messages"][-2:]
    assert assistant == {"role": "assistant", "content": [call]}
    assert results["content"] == [
        {"type": "tool_result", "tool_use_id": "tu_1", "content": "found cry"}
    ]


def test_tool_errors_are_reported_to_claude(client):
    client.messages.create.side_effect = [
        _response("tool_use", _tool_use("nope", {})),
        _response("end_turn", _text("ok")),
    ]
    assert chain.create_aniketh_ai().predict([], [_echo_tool([])]) == "ok"
    (result,) = client.messages.create.call_args_list[1].kwargs["messages"][-1][
        "content"
    ]
    assert result["is_error"] is True
    assert "Unknown tool" in result["content"]


def test_last_round_disallows_tools(client):
    ai = chain.create_aniketh_ai()
    loop = _response("tool_use", _tool_use("search_emojis", {"query": ""}))
    client.messages.create.side_effect = [loop] * ai.max_tool_rounds + [
        _response("end_turn", _text("fine"))
    ]
    assert ai.predict([], [_echo_tool([])]) == "fine"

    calls = client.messages.create.call_args_list
    assert len(calls) == ai.max_tool_rounds + 1
    assert calls[-1].kwargs["tool_choice"] == {"type": "none"}
    assert all("tool_choice" not in c.kwargs for c in calls[:-1])


def test_no_tools_sends_no_tool_params(client):
    chain.create_aniketh_ai().predict([{"role": "user", "content": "hi"}])
    kwargs = client.messages.create.call_args.kwargs
    assert "tools" not in kwargs and "tool_choice" not in kwargs
