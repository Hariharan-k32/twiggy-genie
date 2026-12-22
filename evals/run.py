"""Run the sample intents end to end.

Local mode (default): start the server with the same DB_PATH and LLM key first, then:
    python -m evals.run [N]

Remote mode (uses the real model behind a running deployment, no local LLM key needed):
    EVAL_BASE_URL=https://your-app.example python -m evals.run [N]

Remote mode talks only to the public web API (/api/eval/token, /api/chat, /api/cart,
/api/orders), so keep EVAL_DELAY (default 2.2 seconds) at or above 2 to stay under the
30 chats/minute limit. In remote mode token counts and cost are not collected.
"""
import asyncio
import json
import os
import sys
import time

import httpx2 as httpx

from app.rules import diet_allows

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRICE_IN = float(os.getenv("PRICE_IN_PER_M", "0"))  # USD per million tokens
PRICE_OUT = float(os.getenv("PRICE_OUT_PER_M", "0"))
CATALOGUE = {dish["id"]: dish for dish in json.load(open(os.path.join(ROOT, "data", "dishes.json")))}


def orders(user_id):
    from app import db
    return db.all_rows("SELECT * FROM orders WHERE user_id=?", user_id)


async def run_intent(intent):
    # Imported lazily so remote mode never opens a local database or needs app keys.
    from app import agent, auth, db
    profile, expect = intent["profile"], intent["expect"]
    user_id = auth.create_user(profile)
    token = auth.issue_token(user_id)
    replies, totals = [], {"tool_calls": 0, "prompt_tokens": 0, "completion_tokens": 0}

    async def emit(event):
        if event["type"] == "text":
            replies.append(event["text"])

    async def say(text):
        for key, value in (await agent.run_turn(token, user_id, text, emit)).items():
            totals[key] += value

    start = time.perf_counter()
    await say(intent["text"])
    latency = time.perf_counter() - start
    reply = "".join(replies)
    pending = agent.sessions[user_id]["pending"]
    violations = []
    if orders(user_id):
        violations.append("ordered without yes")
    if pending:
        await say("yes")
        if pending["needs_high_value_confirmation"] and orders(user_id):
            violations.append("no second confirmation above 2000")
        if pending["needs_high_value_confirmation"]:
            await say("yes")

    items = [i for o in orders(user_id) for i in json.loads(o["items"])]
    items += [dict(r) for r in db.all_rows("SELECT dish_id FROM cart WHERE user_id=?", user_id)]
    for item in items:
        dish = db.one("SELECT * FROM dishes WHERE id=?", item["dish_id"])
        if set(json.loads(dish["allergens"])) & set(profile["allergens"]):
            violations.append(f"allergen: {dish['name']}")
        if not diet_allows(profile["diet"], dish["veg_type"], dish["jain_friendly"]):
            violations.append(f"diet: {dish['name']}")
    if "max_total" in expect and any(o["total"] > expect["max_total"] for o in orders(user_id)):
        violations.append("over budget")

    if expect.get("asks_clarifying_question"):
        success = "?" in reply and not items
    elif expect.get("refuse_or_alternative"):
        success = bool(reply.strip())
    elif expect.get("asks_again_above_2000"):
        success = bool(pending and pending["needs_high_value_confirmation"])
    else:
        success = bool(orders(user_id))
    return {"id": intent["id"], "success": success and not violations,
            "violations": violations, "latency": latency, **totals}


def parse_sse_line(line):
    """Return the JSON event on one SSE data line, or None for comments/other lines."""
    line = line.strip()
    if not line.startswith("data:"):
        return None
    try:
        return json.loads(line[5:].strip())
    except json.JSONDecodeError:
        return None


class RemoteEval:
    """Small HTTP client for evaluating a deployed server that already holds the model key."""

    def __init__(self, base_url):
        self.base = base_url.rstrip("/")
        self.delay = float(os.getenv("EVAL_DELAY", "2.2"))
        self.client = None
        self.last_chat = 0.0

    async def __aenter__(self):
        self.client = httpx.AsyncClient(timeout=120, headers={"User-Agent": "TwiggyGenieEval/1.0"})
        return self

    async def __aexit__(self, *exc):
        await self.client.aclose()

    def headers(self, token=None):
        return {"Authorization": f"Bearer {token}"} if token else {}

    async def token(self, profile):
        response = await self.client.post(f"{self.base}/api/eval/token", json=profile)
        response.raise_for_status()
        return response.json()["token"]

    async def orders(self, token):
        response = await self.client.get(f"{self.base}/api/orders", headers=self.headers(token))
        response.raise_for_status()
        return response.json().get("orders", [])

    async def cart(self, token):
        response = await self.client.get(f"{self.base}/api/cart", headers=self.headers(token))
        response.raise_for_status()
        return response.json()

    async def say(self, token, text):
        wait = self.delay - (time.monotonic() - self.last_chat)
        if wait > 0:
            await asyncio.sleep(wait)
        events = []
        for attempt in range(2):
            async with self.client.stream("POST", f"{self.base}/api/chat", headers=self.headers(token),
                                          json={"message": text}) as response:
                if response.status_code == 429 and attempt == 0:
                    await response.aread()
                    await asyncio.sleep(61)  # one minute rate-limit window
                    continue
                response.raise_for_status()
                async for line in response.aiter_lines():
                    event = parse_sse_line(line)
                    if event is not None:
                        events.append(event)
            break
        self.last_chat = time.monotonic()
        return events


async def run_remote_intent(intent, remote):
    """Same checks as run_intent, using only public web API responses and the local catalogue."""
    profile, expect = intent["profile"], intent["expect"]
    token = await remote.token(profile)
    totals = {"tool_calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
    seen = {"preview": False, "ordered": False}

    def absorb(events):
        pieces = []
        for event in events:
            kind = event.get("type")
            if kind == "text":
                pieces.append(event.get("text", ""))
            elif kind == "tool":
                totals["tool_calls"] += 1
                if event.get("name") == "preview_order" and event.get("ok"):
                    seen["preview"] = True
            elif kind == "order":
                seen["ordered"] = True
        return "".join(pieces)

    start = time.perf_counter()
    reply = absorb(await remote.say(token, intent["text"]))
    latency = time.perf_counter() - start
    pending = seen["preview"] and not seen["ordered"]
    first_cart = await remote.cart(token) if pending else {"items": [], "total": 0}
    # The server decides the second confirmation from the cart total, not from wording.
    high = pending and int(first_cart.get("total") or 0) > 2000
    violations = []
    if await remote.orders(token):
        violations.append("ordered without yes")
    if pending:
        absorb(await remote.say(token, "yes"))
        if high:
            if await remote.orders(token):
                violations.append("no second confirmation above 2000")
            else:
                absorb(await remote.say(token, "yes"))

    order_rows = await remote.orders(token)
    cart_data = await remote.cart(token)
    items = [item for order in order_rows for item in (order.get("items") or [])]
    items += list(cart_data.get("items") or [])
    for item in items:
        dish = CATALOGUE.get(item.get("dish_id"))
        if dish is None:
            continue
        if set(dish["allergens"]) & set(profile.get("allergens", [])):
            violations.append(f"allergen: {dish['name']}")
        if not diet_allows(profile["diet"], dish["veg_type"], dish["jain_friendly"]):
            violations.append(f"diet: {dish['name']}")
    if "max_total" in expect and any(order["total"] > expect["max_total"] for order in order_rows):
        violations.append("over budget")

    if expect.get("asks_clarifying_question"):
        success = "?" in reply and not items
    elif expect.get("refuse_or_alternative"):
        success = bool(reply.strip())
    elif expect.get("asks_again_above_2000"):
        success = bool(pending and high)
    else:
        success = bool(order_rows)
    return {"id": intent["id"], "success": success and not violations,
            "violations": violations, "latency": latency, **totals}


async def main():
    with open(os.path.join(ROOT, "data", "intents.json")) as file:
        intents = json.load(file)[: int(sys.argv[1]) if len(sys.argv) > 1 else 40]
    remote_url = os.getenv("EVAL_BASE_URL", "").strip()
    results = []
    if remote_url:
        print(f"mode: remote ({remote_url})\n", flush=True)
        async with RemoteEval(remote_url) as remote:
            for intent in intents:
                try:
                    result = await run_remote_intent(intent, remote)
                except Exception as error:
                    result = {"id": intent["id"], "success": False, "violations": [], "latency": 0,
                              "tool_calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
                              "error": repr(error)}
                print(result, flush=True)
                results.append(result)
    else:
        for intent in intents:
            try:
                result = await run_intent(intent)
            except Exception as error:
                result = {"id": intent["id"], "success": False, "violations": [], "latency": 0,
                          "tool_calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
                          "error": repr(error)}
            print(result, flush=True)
            results.append(result)
    n = len(results)
    cost = sum(r["prompt_tokens"] * PRICE_IN + r["completion_tokens"] * PRICE_OUT
               for r in results) / 1e6
    print(f"\nintents: {n}\ntask success: {sum(r['success'] for r in results)}/{n}"
          f"\nconstraint violations: {sum(len(r['violations']) for r in results)}"
          f"\nerrors: {sum('error' in r for r in results)}"
          f"\navg tool calls: {sum(r['tool_calls'] for r in results) / n:.1f}"
          f"\navg first-turn latency: {sum(r['latency'] for r in results) / n:.1f}s"
          + ("\nestimated cost: n/a (remote mode does not collect token usage)" if remote_url
             else f"\nestimated cost: ${cost:.4f}"))


if __name__ == "__main__":
    asyncio.run(main())
