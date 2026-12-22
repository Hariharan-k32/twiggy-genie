"""Run the sample intents end to end. Start the server first, then: python -m evals.run [N]"""
import asyncio
import json
import os
import sys
import time

# Use the same DB_PATH as the server: the checks read the orders and carts directly.
from app import agent, auth, db
from app.rules import diet_allows

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRICE_IN = float(os.getenv("PRICE_IN_PER_M", "0"))  # USD per million tokens
PRICE_OUT = float(os.getenv("PRICE_OUT_PER_M", "0"))


def orders(user_id):
    return db.all_rows("SELECT * FROM orders WHERE user_id=?", user_id)


async def run_intent(intent):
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


async def main():
    with open(os.path.join(ROOT, "data", "intents.json")) as file:
        intents = json.load(file)[: int(sys.argv[1]) if len(sys.argv) > 1 else 40]
    results = []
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
          f"\nestimated cost: ${cost:.4f}")


asyncio.run(main())
