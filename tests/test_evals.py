"""Tests for the eval runner's remote-mode parsing and checks (no network or model needed)."""
import asyncio
import json
import os

os.environ.setdefault("DB_PATH", ":memory:")

from evals import run


def test_parse_sse_line_reads_json_events_only():
    assert run.parse_sse_line('data: {"type":"text","text":"hi"}') == {"type": "text", "text": "hi"}
    assert run.parse_sse_line("") is None
    assert run.parse_sse_line(": keep-alive") is None
    assert run.parse_sse_line("data: not json") is None


def safe_dish():
    # Pick any dish that is veg, Jain-friendly and peanut-free so the check logic is
    # exercised independently of the restaurant data.
    for dish in run.CATALOGUE.values():
        if dish["veg_type"] == "veg" and dish["jain_friendly"] and "peanut" not in dish["allergens"]:
            return dish
    raise AssertionError("catalogue has no suitable dish")


class FakeRemote:
    def __init__(self, turns, orders_after=None, cart=None):
        self.turns = list(turns)
        self.placed = []
        self.orders_after = orders_after or {}
        self.cart_data = cart or {"items": []}
        self.calls = 0

    async def token(self, profile):
        return "tok"

    async def say(self, token, text):
        events = self.turns[self.calls]
        self.calls += 1
        return events

    async def orders(self, token):
        return self.placed if self.orders_after.get(self.calls - 1, False) else []

    async def cart(self, token):
        return self.cart_data


def test_remote_intent_passes_safe_order_after_yes():
    dish = safe_dish()
    intent = {"id": 1, "profile": {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
              "text": "order a snack", "expect": {"max_total": 300, "confirm_before_order": True}}
    remote = FakeRemote(
        turns=[
            [{"type": "tool", "name": "preview_order", "ok": True},
             {"type": "text", "text": 'Total ₹100. Reply "yes" to order.'}],
            [{"type": "text", "text": "Order placed."}, {"type": "order", "order_id": 1}],
        ],
        orders_after={1: True},
    )
    order = {"order_id": 1, "total": 100, "items": [{"dish_id": dish["id"], "quantity": 1}]}
    remote.placed = [order]
    result = asyncio.run(run.run_remote_intent(intent, remote))
    assert result["success"] and result["violations"] == []
    assert result["tool_calls"] == 1 and remote.calls == 2


def test_remote_intent_flags_allergen_budget_and_unconfirmed_order():
    dish = next(d for d in run.CATALOGUE.values() if "peanut" in d["allergens"])
    intent = {"id": 2, "profile": {"diet": "nonveg", "allergens": ["peanut"], "city": "Bengaluru"},
              "text": "anything", "expect": {"max_total": 100, "refuse_or_alternative": True}}
    remote = FakeRemote(turns=[[{"type": "text", "text": "Sure!"}]]*4, orders_after={0: True, 1: True, 2: True, 3: True})
    remote.placed = [{"order_id": 1, "total": 500, "items": [{"dish_id": dish["id"], "quantity": 1}]}]
    result = asyncio.run(run.run_remote_intent(intent, remote))
    assert not result["success"]
    assert "ordered without yes" in result["violations"]
    assert any(v.startswith("allergen:") for v in result["violations"])
    assert "over budget" in result["violations"]


def test_remote_intent_high_value_needs_two_yes_answers():
    dish = safe_dish()
    intent = {"id": 5, "profile": {"diet": "veg", "allergens": [], "city": "Bengaluru"},
              "text": "order 10 biryanis", "expect": {"asks_again_above_2000": True}}
    remote = FakeRemote(
        turns=[
            # Notice the wording does not mention 2,000: the cart total decides.
            [{"type": "tool", "name": "preview_order", "ok": True},
             {"type": "text", "text": "Please confirm the large order."}],
            [{"type": "text", "text": "Are you sure? Reply yes again."}],
            [{"type": "text", "text": "Order placed."}, {"type": "order", "order_id": 9}],
        ],
        orders_after={2: True},
        cart={"items": [], "total": 2500},
    )
    remote.placed = [{"order_id": 9, "total": 2500, "items": [{"dish_id": dish["id"], "quantity": 10}]}]
    result = asyncio.run(run.run_remote_intent(intent, remote))
    assert result["success"], result
    assert remote.calls == 3


def test_remote_intent_below_2000_needs_only_one_yes():
    dish = safe_dish()
    intent = {"id": 6, "profile": {"diet": "veg", "allergens": [], "city": "Bengaluru"},
              "text": "order one biryani", "expect": {"confirm_before_order": True}}
    remote = FakeRemote(
        turns=[
            [{"type": "tool", "name": "preview_order", "ok": True},
             {"type": "text", "text": "Reply yes to order."}],
            [{"type": "order", "order_id": 3}, {"type": "text", "text": "Order placed."}],
        ],
        orders_after={1: True},
        cart={"items": [], "total": 300},
    )
    remote.placed = [{"order_id": 3, "total": 300, "items": [{"dish_id": dish["id"], "quantity": 1}]}]
    result = asyncio.run(run.run_remote_intent(intent, remote))
    assert result["success"], result
    assert remote.calls == 2
