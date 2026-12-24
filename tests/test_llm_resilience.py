"""Tests for model rate-limit cooldowns, fallback models and busy errors."""
import asyncio
import os

import pytest
import httpx2 as httpx

from app import llm


async def noop(_piece):
    pass


def test_header_duration_and_retry_wait():
    assert llm._header_seconds("23h16m48s") == 23 * 3600 + 16 * 60 + 48
    assert llm._header_seconds("585ms") == pytest.approx(0.585)
    assert llm._header_seconds("1.5") == 1.5
    assert llm._header_seconds(None) is None
    assert llm._retry_wait(httpx.Response(429, headers={"retry-after": "3"})) == 3.0


def test_retry_wait_uses_the_exhausted_bucket():
    daily = httpx.Response(429, headers={
        "x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "23h",
        "x-ratelimit-remaining-tokens": "100", "x-ratelimit-reset-tokens": "1s"})
    assert llm._retry_wait(daily) == 23 * 3600
    tokens = httpx.Response(429, headers={
        "x-ratelimit-remaining-requests": "5", "x-ratelimit-reset-requests": "23h",
        "x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "1500ms"})
    assert llm._retry_wait(tokens) == 1.5


def test_stream_once_parses_sse_and_reports_429_wait():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "4"})
        return httpx.Response(200, content=(
            'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n'
            'data: [DONE]\n\n').encode())

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(llm._Retryable) as error:
                await llm._stream_once(client, "m", [], [], "k", noop)
            assert error.value.wait == 4.0
            pieces = []

            async def on_text(piece):
                pieces.append(piece)

            message, _ = await llm._stream_once(client, "m", [], [], "k", on_text)
            assert message == {"role": "assistant", "content": "Hi"}
            assert pieces == ["Hi"]

    asyncio.run(run())


def test_chat_skips_model_on_long_cooldown_and_falls_back(monkeypatch):
    llm._cooldowns.clear()
    monkeypatch.setattr(llm, "MODEL", "primary")
    monkeypatch.setattr(llm, "FALLBACK_MODEL", "fallback-a,fallback-b")
    calls = []

    async def fake_stream(client, model, messages, tools, key, on_text):
        calls.append(model)
        if model == "primary":
            raise llm._Retryable(3600)
        return {"role": "assistant", "content": model}, {"prompt_tokens": 1}

    monkeypatch.setattr(llm, "_stream_once", fake_stream)
    message, usage = asyncio.run(llm.chat([], [], noop))
    assert message["content"] == "fallback-a"
    assert usage == {"prompt_tokens": 1}
    assert calls == ["primary", "fallback-a"]
    calls.clear()
    message, _ = asyncio.run(llm.chat([], [], noop))
    assert message["content"] == "fallback-a"
    assert calls == ["fallback-a"]  # the exhausted primary is not retried
    llm._cooldowns.clear()


def test_chat_raises_model_busy_when_all_models_need_a_long_wait(monkeypatch):
    llm._cooldowns.clear()
    monkeypatch.setattr(llm, "MODEL", "one")
    monkeypatch.setattr(llm, "FALLBACK_MODEL", "two")
    monkeypatch.setattr(llm, "RETRY_BUDGET", 0.2)

    async def fake_stream(*args, **kwargs):
        raise llm._Retryable(60)

    monkeypatch.setattr(llm, "_stream_once", fake_stream)
    with pytest.raises(llm.ModelBusy):
        asyncio.run(llm.chat([], [], noop))
    llm._cooldowns.clear()


def test_chat_retries_a_short_token_cooldown(monkeypatch):
    llm._cooldowns.clear()
    monkeypatch.setattr(llm, "MODEL", "one")
    monkeypatch.setattr(llm, "FALLBACK_MODEL", "")
    monkeypatch.setattr(llm, "RETRY_BUDGET", 1.0)
    calls = []

    async def fake_stream(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise llm._Retryable(0.05)
        return {"role": "assistant", "content": "ok"}, {}

    monkeypatch.setattr(llm, "_stream_once", fake_stream)
    message, _ = asyncio.run(llm.chat([], [], noop))
    assert message["content"] == "ok"
    assert len(calls) == 2
    llm._cooldowns.clear()


def test_model_names_reads_comma_separated_fallbacks(monkeypatch):
    monkeypatch.setattr(llm, "MODEL", "primary")
    monkeypatch.setattr(llm, "FALLBACK_MODEL", "fallback-a, fallback-b,primary")
    assert llm._model_names() == ["primary", "fallback-a", "fallback-b"]
