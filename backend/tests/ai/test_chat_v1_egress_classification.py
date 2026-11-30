"""V1 chat requests classify conversation history as internal data."""

from __future__ import annotations

import asyncio

from ai.api import chat_v1 as chat_v1_api


def _prepare_request(monkeypatch):
    prior_assistant_prose = "昨晚的维护安排为 18:00 至 20:00，核心链路需重点观察。"
    captured: list[dict] = []
    appended: list[dict] = []

    async def no_quota_limit(_user_id: str) -> None:
        return None

    monkeypatch.setattr(chat_v1_api, "_enforce_daily_quota", no_quota_limit)
    monkeypatch.setattr(chat_v1_api, "get_context", lambda **_: {
        "conversation": {"context_budget": 8192},
        "messages": [{"role": "assistant", "content": prior_assistant_prose}],
    })
    monkeypatch.setattr(chat_v1_api, "append_message", lambda **kwargs: appended.append(kwargs))
    monkeypatch.setattr(chat_v1_api.copilot_scope, "resolve_scope", lambda _user: {})
    monkeypatch.setattr(chat_v1_api.copilot_scope, "scope_fingerprint", lambda _scope: "test-scope")
    monkeypatch.setattr(chat_v1_api.copilot_scope, "scope_is_restricted", lambda _scope: False)
    request = chat_v1_api.ChatRequest(
        messages=[chat_v1_api.ChatMessage(role="user", content="请继续说明这个安排。")],
        conversation_id="conv-v1-classification",
    )
    user = {"username": "alice", "tenant_id": "tenant-a", "role": "operator"}
    return request, user, captured, appended, prior_assistant_prose


def test_v1_chat_marks_conversation_history_internal(monkeypatch):
    request, user, captured, appended, prior_assistant_prose = _prepare_request(monkeypatch)

    async def fake_chat(*_args, **kwargs):
        captured.append(kwargs)
        return {
            "content": "继续关注维护窗口内的链路状态。",
            "finish_reason": "stop",
            "input_tokens": 10,
            "output_tokens": 8,
        }

    monkeypatch.setattr(chat_v1_api.llm_gateway, "chat", fake_chat)

    result = asyncio.run(chat_v1_api.chat(request, user=user))

    assert result["content"] == "继续关注维护窗口内的链路状态。"
    assert len(captured) == 1
    assert captured[0]["data_classification"] == "INTERNAL"
    assert any(
        item["role"] == "assistant" and item["content"] == prior_assistant_prose
        for item in captured[0]["messages"]
    )
    assert appended[-1]["role"] == "assistant"


def test_v1_chat_stream_marks_conversation_history_internal(monkeypatch):
    request, user, captured, appended, prior_assistant_prose = _prepare_request(monkeypatch)

    async def fake_chat_stream(*_args, **kwargs):
        captured.append(kwargs)
        yield "继续关注维护窗口内的链路状态。"

    monkeypatch.setattr(chat_v1_api.llm_gateway, "chat_stream", fake_chat_stream)

    async def collect():
        response = await chat_v1_api.chat_stream(request, user=user)
        chunks = [
            chunk.decode() if isinstance(chunk, bytes) else chunk
            async for chunk in response.body_iterator
        ]
        return response, "".join(chunks)

    response, body = asyncio.run(collect())

    assert response.status_code == 200
    assert "event: token" in body
    assert len(captured) == 1
    assert captured[0]["data_classification"] == "INTERNAL"
    assert any(
        item["role"] == "assistant" and item["content"] == prior_assistant_prose
        for item in captured[0]["messages"]
    )
    assert appended[-1]["role"] == "assistant"
