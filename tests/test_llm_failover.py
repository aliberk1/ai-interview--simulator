import asyncio
import httpx
import pytest

from services import llm_router as router
from agents.graph import stream_external_llm_tokens


@pytest.fixture
def route(monkeypatch):
    for key, value in dict(
        LLM_PROVIDER="gemini",
        GEMINI_API_KEY="a" * 40,
        OPENAI_API_KEY="b" * 40,
        LLM_FALLBACK_ORDER="gemini,openai,groq",
        GROQ_API_KEY="c" * 40,
        LLM_COOLDOWN_SECONDS=10,
    ).items():
        monkeypatch.setattr(router.settings, key, value)
    monkeypatch.setattr(router, "_until", {})
    calls = []
    responses = []

    def send(req):
        calls.append(req)
        return responses.pop(0)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(send))
    )
    return calls, responses


async def test_stream_429(route, monkeypatch):
    calls, replies = route
    replies.extend(
        [
            httpx.Response(429),
            httpx.Response(
                200, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]'
            ),
        ]
    )
    assert [t async for t in stream_external_llm_tokens("system", [])] == ["ok"]
    assert len(calls) == 2 and "x-goog-api-key" in calls[0].headers
    assert "authorization" in calls[1].headers
    assert router.available() == ["openai", "groq"]
    assert "gemini" in router.cooldowns()
    router._until["gemini"] = 0
    assert router.available()[0] == "gemini"


async def test_json_failover(route):
    calls, replies = route
    replies.extend(
        [
            httpx.Response(503),
            httpx.Response(200, json={}),
            httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]}),
        ]
    )
    assert await router.complete([], json_mode=True) == ("groq", "{}")
    assert calls[-1].url.host == "api.groq.com"
    assert "gemini" in router.cooldowns()


async def test_partial_and_cancel(route):
    calls, replies = route
    replies.append(
        httpx.Response(
            200,
            text='data: {"candidates":[{"content":{"parts":[{"text":"first"}]}}]}\n\ndata: broken',
        )
    )
    assert [t async for t in router.stream([])] == ["first"]
    cancel = asyncio.Event()
    cancel.set()
    assert not [t async for t in router.stream([], cancel)]
    assert len(calls) == 1


async def test_mock(route, monkeypatch):
    monkeypatch.setattr(router.settings, "LLM_PROVIDER", "mock")
    assert await router.complete([]) == (None, None)
    assert not route[0]
