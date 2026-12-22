"""Streaming client for any OpenAI-compatible API (Gemini, Groq, OpenRouter)."""
import asyncio
import json
import os

import httpx2 as httpx

BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")


async def chat(messages: list[dict], tools: list[dict], on_text) -> tuple[dict, dict]:
    """Return (assistant message, token usage). on_text receives text as it arrives."""
    body = {"model": MODEL, "messages": messages, "tools": tools, "temperature": 0.2,
            "stream": True, "stream_options": {"include_usage": True}}
    key = os.getenv("LLM_API_KEY", "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(timeout=60) as client:
        for attempt in range(4):
            async with client.stream("POST", f"{BASE_URL}/chat/completions",
                                     json=body, headers=headers) as response:
                if response.status_code == 429 and attempt < 3:
                    await asyncio.sleep(5 * 2**attempt)  # free tiers rate limit often
                    continue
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
                        key = part.get("index", len(calls))
                        call = calls.setdefault(key, {"type": "function",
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
    raise RuntimeError("model API is rate limited")
