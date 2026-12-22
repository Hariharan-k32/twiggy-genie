"""Real MCP client against a running server: python -m tests.mcp_smoke"""
import asyncio
import os

import httpx2 as httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

BASE = os.getenv("BASE_URL", "http://localhost:8000")


async def main():
    profile = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    async with httpx.AsyncClient() as web:
        assert (await web.post(f"{BASE}/mcp", json={})).status_code == 401
        token = (await web.post(f"{BASE}/api/eval/token", json=profile)).json()["token"]
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as web:
        async with streamable_http_client(f"{BASE}/mcp", http_client=web) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                print([t.name for t in (await session.list_tools()).tools])
                found = await session.call_tool("search_restaurants", {"max_price": 300, "min_spice": 3})
                dish = found.structured_content["result"][0]["dishes"][0]
                await session.call_tool("add_to_cart", {"dish_id": dish["dish_id"]})
                preview = (await session.call_tool("preview_order", {})).structured_content
                order = await session.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]})
                print(dish["name"], order.structured_content)
                bad = await session.call_tool("place_order", {"confirmation_id": "nope"})
                print("rejected:", bad.is_error, bad.content[0].text)


asyncio.run(main())
