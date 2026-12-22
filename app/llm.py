"""Streaming client for any OpenAI-compatible API (Gemini, Groq, OpenRouter)."""
import asyncio
import json
import os

import httpx2 as httpx

BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "openai/gpt-oss-20b")


async def _stream_once(client, model, messages, tools, key, on_text):
    """One streamed completion. Returns (None, None) when the model is rate limited (429)."""
    body = {"model": model, "messages": messages, "tools": tools, "temperature": 0.2,
            "stream": True, "stream_options": {"include_usage": True}}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with client.stream("POST", f"{BASE_URL}/chat/completions", json=body, headers=headers) as response:
        if response.status_code == 429:
            return None, None
        if response.status_code != 200:
            raise RuntimeError(f"model API returned {response.status_code}")
        text, calls, usage = "", {}, {}
        async for line in response.aiter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            chunk = json.loads(line[6:])
            usage = chunk.get("usage") or usage
            if not chunk.get("choices"):
                continue
            delta = chunk["choices"][0].get("delta") or {}
            if delta.get("content"):
                text += delta["content"]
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
        message = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = list(calls.values())
        return message, usage


async def chat(messages: list[dict], tools: list[dict], on_text) -> tuple[dict, dict]:
    """Return (assistant message, token usage). on_text receives text as it arrives.
    If the primary model is rate limited (429), fall back to FALLBACK_MODEL immediately."""
    models = [MODEL] + ([FALLBACK_MODEL] if FALLBACK_MODEL and FALLBACK_MODEL != MODEL else [])
    key = os.getenv("LLM_API_KEY", "")
    async with httpx.AsyncClient(timeout=60) as client:
        for cycle in range(3):
            for model in models:
                message, usage = await _stream_once(client, model, messages, tools, key, on_text)
                if message is not None:
                    return message, usage
            await asyncio.sleep(2 * (cycle + 1))  # both models busy; brief backoff
    raise RuntimeError("model API is rate limited")
