"""Streaming client for any OpenAI-compatible API (Gemini, Groq, OpenRouter)."""
import asyncio
import json
import os
import re
import time

import httpx2 as httpx

BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
# Comma-separated fallback models. Each model has its own provider quota, so a
# daily 100-request limit on one model does not stop Genie from answering.
FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "openai/gpt-oss-20b,qwen/qwen3.8-27b")

# Total seconds one chat() call may wait/retry before telling the user Genie is busy.
RETRY_BUDGET = float(os.getenv("LLM_RETRY_BUDGET", "10"))
MAX_ATTEMPTS = 4
_cooldowns: dict[str, float] = {}

_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)", re.IGNORECASE)
_DURATION_SCALE = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


class ModelBusy(RuntimeError):
    """Every configured model is rate limited or temporarily unavailable."""


class _Retryable(Exception):
    """One model failed for this request (429, 5xx, timeout or connection error)."""

    def __init__(self, wait: float | None = None):
        super().__init__()
        self.wait = wait


def _header_seconds(value) -> float | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    parts = _DURATION.findall(text)
    if not parts:
        return None
    return sum(float(amount) * _DURATION_SCALE[unit.lower()] for amount, unit in parts)


def _retry_wait(response) -> float:
    """How long this model is rate limited for, using the provider's headers."""
    waits = []
    retry_after = _header_seconds(response.headers.get("retry-after"))
    if retry_after is not None:
        waits.append(retry_after)
    for remaining, reset in (("x-ratelimit-remaining-requests", "x-ratelimit-reset-requests"),
                             ("x-ratelimit-remaining-tokens", "x-ratelimit-reset-tokens")):
        left = _header_seconds(response.headers.get(remaining))
        if left is not None and left <= 0:
            seconds = _header_seconds(response.headers.get(reset))
            if seconds is not None:
                waits.append(seconds)
    return max(waits) if waits else 2.0


def _model_names() -> list[str]:
    raw = [MODEL, *(str(FALLBACK_MODEL).split(",") if FALLBACK_MODEL else [])]
    return list(dict.fromkeys(name.strip() for name in raw if name and name.strip()))


async def _stream_once(client, model, messages, tools, key, on_text):
    """One streamed completion. Raises _Retryable when this model cannot serve."""
    body = {"model": model, "messages": messages, "tools": tools, "temperature": 0.2,
            "stream": True, "stream_options": {"include_usage": True}}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    text, calls, usage = "", {}, {}
    emitted = False
    try:
        async with client.stream("POST", f"{BASE_URL}/chat/completions", json=body, headers=headers) as response:
            if response.status_code == 429:
                raise _Retryable(_retry_wait(response))
            if response.status_code != 200:
                raise _Retryable(None)
            async for line in response.aiter_lines():
                if not line.startswith("data: ") or line == "data: [DONE]":
                    continue
                chunk = json.loads(line[6:])
                if isinstance(chunk, dict) and chunk.get("error"):
                    raise ValueError(str(chunk["error"]))
                usage = chunk.get("usage") or usage
                if not chunk.get("choices"):
                    continue
                delta = chunk["choices"][0].get("delta") or {}
                if delta.get("content"):
                    text += delta["content"]
                    emitted = True
                    await on_text(delta["content"])
                for part in delta.get("tool_calls") or []:
                    index = part.get("index", len(calls))
                    call = calls.setdefault(index, {"type": "function",
                                                    "function": {"name": "", "arguments": ""}})
                    for name, value in part.items():
                        if name not in ("index", "function") and value:
                            call[name] = value  # id, plus provider extras
                    function = part.get("function") or {}
                    call["function"]["name"] += function.get("name") or ""
                    call["function"]["arguments"] += function.get("arguments") or ""
    except _Retryable:
        raise
    except (httpx.HTTPError, ValueError, KeyError) as error:
        if emitted:
            # Retrying would duplicate text the user already saw.
            raise ModelBusy("model stream interrupted") from error
        raise _Retryable(None) from error
    message = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = list(calls.values())
    return message, usage


async def chat(messages: list[dict], tools: list[dict], on_text) -> tuple[dict, dict]:
    """Return (assistant message, token usage). on_text receives text as it arrives.
    Models are tried in order; a 429 cools that model down using Retry-After/reset
    headers so exhausted or busy models do not block the remaining fallbacks."""
    models = _model_names()
    key = os.getenv("LLM_API_KEY", "")
    started = time.monotonic()
    for attempt in range(MAX_ATTEMPTS):
        now = time.monotonic()
        ready = [model for model in models if _cooldowns.get(model, 0) <= now]
        if not ready:
            earliest = min(_cooldowns.get(model, 0) for model in models)
            wait = earliest - now
            if wait > RETRY_BUDGET or (now - started) + wait > RETRY_BUDGET:
                raise ModelBusy("model API is rate limited")
            await asyncio.sleep(max(0.05, wait))
            continue
        async with httpx.AsyncClient(timeout=60) as client:
            for model in ready:
                try:
                    message, usage = await _stream_once(client, model, messages, tools, key, on_text)
                except _Retryable as error:
                    wait = error.wait if error.wait is not None else min(2.0, 0.5 * (2 ** attempt))
                    _cooldowns[model] = time.monotonic() + max(wait, 0.2)
                    continue
                _cooldowns.pop(model, None)
                return message, usage
    raise ModelBusy("model API is rate limited or unavailable")
