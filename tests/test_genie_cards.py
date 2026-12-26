"""Tests for Genie menu cards in chat, one-restaurant cart switching, and API safety."""
import hashlib
import json
import os
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

os.environ.setdefault("DB_PATH", ":memory:")

from types import SimpleNamespace
import pytest
from starlette.testclient import TestClient

from app import agent, auth, db, server, shop
from app.images import dish_image
from app.rules import ShopError

ROOT = Path(__file__).resolve().parent.parent
db.init()
client = TestClient(server.app)


def open_restaurant_dishes():
    """Return two safe dishes from two different open Bengaluru restaurants."""
    rows = db.all_rows(
        "SELECT d.id dish_id, d.name dish_name, r.id restaurant_id, r.name restaurant_name "
        "FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
        "WHERE r.city='Bengaluru' AND r.is_open=1 AND d.veg_type='nonveg' "
        "AND d.allergens='[]' ORDER BY r.id, d.id")
    first = rows[0]
    second = next(row for row in rows if row["restaurant_id"] != first["restaurant_id"])
    return first, second


def test_card_event_sanitises_search_and_menu_results(monkeypatch):
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Bengaluru", "budget": 500})
    found = shop.search(user, limit=5)
    # The real MCP client wraps a top-level list result under "result".
    event = agent.card_event("search_restaurants", {"result": found})
    assert event["type"] == "cards"
    assert event["title"] and event["subtitle"]
    assert 1 <= len(event["dishes"]) <= 6
    for card in event["dishes"]:
        assert set(card) == {"dish_id", "name", "price", "restaurant", "rating",
                             "spice_level", "veg_type", "eta_minutes", "image"}
        dataset = {d["id"]: d["image"] for d in json.loads(
            (ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))}
        assert card["image"] == dataset[card["dish_id"]]
        assert (ROOT / "web" / card["image"].lstrip("/")).is_file()
        assert card["restaurant"]
        assert "allergens" not in card
    ratings = [card["rating"] for card in event["dishes"]]
    assert ratings == sorted(ratings, reverse=True)

    restaurant = found[0]
    menu = shop.menu(user, restaurant["restaurant_id"])
    menu_event = agent.card_event("get_menu", menu)
    assert menu_event["type"] == "cards"
    assert restaurant["name"] in menu_event["title"]
    assert 1 <= len(menu_event["dishes"]) <= 8
    assert all(card["restaurant"] == restaurant["name"] for card in menu_event["dishes"])
    assert agent.card_event("search_restaurants", {"result": []}) is None
    assert agent.card_event("get_menu", {"name": "Empty", "dishes": []}) is None
    assert agent.card_event("view_cart", {"items": []}) is None


def test_restaurant_list_request_emits_safe_restaurant_cards():
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Bengaluru", "budget": 500},
                            email="restaurants-agent@example.com")
    found = shop.search(user, limit=5)
    restaurants = {r["id"]: r for r in json.loads(
        (ROOT / "data" / "restaurants.json").read_text(encoding="utf-8"))}

    event = agent.card_event("search_restaurants", {"result": found},
                             "show me restaurants in Bengaluru")
    assert event["type"] == "restaurants"
    assert event["title"] == "Restaurants in Bengaluru"
    assert "dishes" not in event
    assert 1 <= len(event["restaurants"]) <= 6
    ids = [card["restaurant_id"] for card in event["restaurants"]]
    assert len(ids) == len(set(ids))
    for card in event["restaurants"]:
        assert set(card) == {"restaurant_id", "name", "cuisine", "rating", "city", "image"}
        assert card["city"] == "Bengaluru"
        assert card["image"] == restaurants[card["restaurant_id"]]["image"]
        assert card["image"].startswith("/images/")
        assert (ROOT / "web" / card["image"].lstrip("/")).is_file()

    # Ambiguous phrasing that asks about a dish keeps showing dish cards.
    for text in ("which restaurant has the best vada pav", "I want a burger",
                 "order from Spice House 7, whatever they recommend"):
        dish_event = agent.card_event("search_restaurants", {"result": found}, text)
        assert dish_event["type"] == "cards", text
        assert dish_event["dishes"], text
    for text in ("show me restaurants in Bengaluru", "list restaurants",
                 "best restaurants near me", "which restaurants are open?",
                 "suggest some places to eat", "give me restaurant options"):
        assert agent._wants_restaurant_list(text), text
    assert not agent._wants_restaurant_list("which restaurant has the best vada pav")
    assert not agent._wants_restaurant_list("order vada pav from a restaurant")

    burgers = agent.card_event(
        "search_restaurants",
        {"result": shop.search(user, query="burger", limit=5)},
        "I want a burger")
    assert burgers["type"] == "cards"
    assert burgers["dishes"] and all("burger" in d["name"].lower() for d in burgers["dishes"])


def test_run_turn_emits_restaurant_cards_for_restaurant_list(monkeypatch):
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Bengaluru", "budget": 500},
                            email="restaurants-turn@example.com")
    token = auth.issue_token(user)
    agent.sessions.pop(user, None)
    mcp = LocalMCP(user)
    monkeypatch.setattr(agent, "mcp_session", lambda _token: _session(mcp))
    install_fake_model(monkeypatch, [
        tool_turn("search_restaurants", {"limit": 6}),
        text_turn("Here are open Bengaluru restaurants — which menu should I open?"),
    ])
    events = []

    async def emit(event):
        events.append(event)

    import asyncio
    asyncio.run(agent.run_turn(token, user, "list restaurants in Bengaluru", emit))
    restaurant_events = [event for event in events if event["type"] == "restaurants"]
    assert len(restaurant_events) == 1
    assert not [event for event in events if event["type"] == "cards"]
    cards = restaurant_events[0]["restaurants"]
    assert 1 <= len(cards) <= 6
    assert all("restaurant_id" in card and "city" in card for card in cards)
    tool_index = next(i for i, e in enumerate(events)
                      if e["type"] == "tool" and e["name"] == "search_restaurants")
    card_index = next(i for i, e in enumerate(events) if e["type"] == "restaurants")
    assert tool_index < card_index


def test_pure_restaurant_list_request_prefetches_cards_without_trusting_model(monkeypatch):
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Chennai", "budget": 500},
                            email="prefetch-restaurants@example.com")
    token = auth.issue_token(user)
    agent.sessions.pop(user, None)
    mcp = LocalMCP(user)
    monkeypatch.setattr(agent, "mcp_session", lambda _token: _session(mcp))
    # The model only writes the intro; it never calls search_restaurants itself.
    seen = install_fake_model(monkeypatch, [
        text_turn("Here are open restaurants in Chennai — which menu should I open?"),
    ])
    events = []

    async def emit(event):
        events.append(event)

    import asyncio
    asyncio.run(agent.run_turn(token, user, "show restaurants in chennai", emit))
    restaurant_events = [event for event in events if event["type"] == "restaurants"]
    assert len(restaurant_events) == 1
    assert restaurant_events[0]["title"] == "Restaurants in Chennai"
    assert 1 <= len(restaurant_events[0]["restaurants"]) <= 6
    tool_messages = [json.loads(message["content"]) for message in seen]
    assert any(isinstance(m, dict) and m.get("matched_restaurant_count", 0) > 6
               for m in tool_messages)
    # "show menu cards" is also a restaurant-list request; naming a restaurant is not.
    assert agent._wants_restaurant_list("show menu cards")
    assert agent._wants_restaurant_list("show me the menu")
    assert not agent._wants_restaurant_list("open the menu at Spice House")
    assert agent._strip_list_words("how many restaurants in Chennai") == ""
    assert agent._strip_list_words("biryani restaurants in Chennai") == "biryani"


def test_how_many_restaurants_request_returns_restaurant_cards_and_count():
    user = auth.create_user({"diet": "nonveg", "allergens": [],
                             "city": "Chennai", "budget": 500},
                            email="how-many-restaurants@example.com")
    raw = {"result": shop.search(user, limit=agent.SEARCH_FETCH_LIMIT)}
    state = agent.new_session()
    for text in ("how many restaurants in Chennai", "how many restuarants in chennai"):
        assert agent._wants_restaurant_list(text), text
        data = agent._fresh_tool_data("search_restaurants", raw, text, state)
        event = agent.card_event("search_restaurants", data, text)
        assert event["type"] == "restaurants", text
        assert data["matched_restaurant_count"] == len(raw["result"]) > 6
        assert len(event["restaurants"]) == 6
        assert "matched_restaurant_count" in data["note"]


def test_already_shown_note_says_dish_exists_not_missing():
    user = auth.create_user({"diet": "nonveg", "allergens": ["shellfish"],
                             "city": "Chennai", "budget": 500},
                            email="typo-shown@example.com")
    state = agent.new_session()
    first = {"result": shop.search(user, query="mutton biriyani", max_price=500,
                                   limit=agent.SEARCH_FETCH_LIMIT)}
    shown = agent._fresh_tool_data("search_restaurants", first, "mutton biriyani", state)
    event = agent.card_event("search_restaurants", shown, "mutton biriyani")
    assert event and [card["name"] for card in event["dishes"]] == ["Mutton Biryani"]
    # Asking again with another spelling finds the same dish, already shown, not "missing".
    for text in ("muttin biriyani", "mutton biryani", "mutton biriyani"):
        again = {"result": shop.search(user, query=text, max_price=500,
                                       limit=agent.SEARCH_FETCH_LIMIT)}
        filtered = agent._fresh_tool_data("search_restaurants", again, text, state)
        assert filtered["already_shown"] is True and filtered["result"] == []
        assert "Do not say it is not on the menu" in filtered["note"]
        assert "already showed it above" in filtered["note"]
        assert agent.card_event("search_restaurants", filtered, text) is None


def test_no_match_search_explains_without_blaming_budget():
    user = auth.create_user({"diet": "nonveg", "allergens": ["shellfish"],
                             "city": "Chennai", "budget": 500},
                            email="no-match@example.com")
    state = agent.new_session()
    for text in ("chettinad biriyani", "pizza"):
        raw = {"result": shop.search(user, query=text, max_price=500,
                                     limit=agent.SEARCH_FETCH_LIMIT)}
        data = agent._fresh_tool_data("search_restaurants", raw, text, state)
        assert data["result"] == []
        assert not data.get("already_shown")
        assert "No dishes matched" in data["note"]
        assert "only if you passed max_price" in data["note"]
        assert agent.card_event("search_restaurants", data, text) is None


def test_filtered_menu_says_shown_dishes_are_still_on_the_menu():
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Bengaluru", "budget": 500},
                            email="menu-note@example.com")
    raw = {"result": shop.search(user, limit=agent.SEARCH_FETCH_LIMIT)}
    first = raw["result"][0]
    menu = shop.menu(user, first["restaurant_id"])
    state = agent.new_session()
    shown = first["dishes"][0]
    state["shown_dishes"].add(shown["dish_id"])
    state["shown_bases"].add(agent._dish_base(shown["name"]))
    data = agent._fresh_tool_data("get_menu", menu, f"open {menu['name']}", state)
    assert data["omitted_already_shown"] >= 1
    assert "still on the menu" in data["note"]
    assert all(dish["dish_id"] != shown["dish_id"] for dish in data["dishes"])


def test_fresh_tool_data_never_repeats_shown_dishes():
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Bengaluru", "budget": 500},
                            email="dedupe-dishes@example.com")
    state = agent.new_session()
    raw = {"result": shop.search(user, limit=agent.SEARCH_FETCH_LIMIT)}
    expected = {agent._dish_base(dish["name"])
                for group in raw["result"] for dish in group["dishes"]}
    assert len(expected) > 12
    seen_bases, seen_ids = set(), set()
    for _ in range(len(expected) + 2):
        data = agent._fresh_tool_data("search_restaurants", raw, "anything", state)
        event = agent.card_event("search_restaurants", data, "anything")
        if event is None:
            assert data["already_shown"] is True and data["result"] == []
            break
        cards = event["dishes"]
        ids = [dish["dish_id"] for dish in cards]
        bases = [agent._dish_base(dish["name"]) for dish in cards]
        images = [dish["image"] for dish in cards]
        assert ids and len(ids) == len(set(ids))
        assert len(bases) == len(set(bases)) == len(ids)
        assert len(images) == len(set(images)) == len(ids)
        assert not set(ids) & seen_ids
        assert not set(bases) & seen_bases
        returned = [dish for group in data["result"] for dish in group["dishes"]]
        assert {agent._dish_base(dish["name"]) for dish in returned} == set(bases)
        seen_ids.update(ids)
        seen_bases.update(bases)
    else:
        pytest.fail("search never reported that all matching dishes were already shown")
    assert seen_bases == expected
    assert state["shown_bases"] == expected
    assert state["shown_dishes"] == seen_ids


def test_fresh_tool_data_never_repeats_shown_restaurants():
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Mumbai", "budget": 500},
                            email="dedupe-restaurants@example.com")
    state = agent.new_session()
    text = "show me restaurants in Mumbai"
    raw = {"result": shop.search(user, limit=agent.SEARCH_FETCH_LIMIT)}
    expected = {group["restaurant_id"] for group in raw["result"]}
    assert len(expected) > 12
    seen = []
    for _ in range(len(expected) + 2):
        data = agent._fresh_tool_data("search_restaurants", raw, text, state)
        event = agent.card_event("search_restaurants", data, text)
        if event is None:
            assert data["already_shown"] is True and data["result"] == []
            break
        ids = [restaurant["restaurant_id"] for restaurant in event["restaurants"]]
        assert ids and len(ids) == len(set(ids))
        assert not set(ids) & set(seen)
        seen.extend(ids)
    else:
        pytest.fail("restaurant list never reported that all matches were already shown")
    assert set(seen) == expected
    assert state["shown_restaurants"] == expected


def test_fresh_tool_data_never_repeats_shown_menu_dishes():
    user = auth.create_user({"diet": "nonveg", "allergens": [],
                             "city": "Delhi", "budget": 500},
                            email="dedupe-menu@example.com")
    state = agent.new_session()
    raw = {"result": shop.search(user, limit=agent.SEARCH_FETCH_LIMIT)}
    # Pick a full menu with more base dishes than fit in one batch (8 + 2 burgers).
    menu = None
    for group in raw["result"]:
        candidate = shop.menu(user, group["restaurant_id"])
        if len({agent._dish_base(dish["name"]) for dish in candidate["dishes"]}) > (
                agent.MENU_CARD_LIMIT):
            menu = candidate
            break
    assert menu is not None
    expected = {agent._dish_base(dish["name"]) for dish in menu["dishes"]}
    # Menus carry several variants of the same base dish; only one card per base is shown.
    assert len(expected) == agent.MENU_CARD_LIMIT + 2
    assert len(menu["dishes"]) > len(expected)
    seen_bases, seen_ids = set(), set()
    for _ in range(len(expected) + 2):
        data = agent._fresh_tool_data("get_menu", menu, f"open {menu['name']}", state)
        event = agent.card_event("get_menu", data, f"open {menu['name']}")
        if event is None:
            assert data["already_shown"] is True and data["dishes"] == []
            break
        cards = event["dishes"]
        ids = [dish["dish_id"] for dish in cards]
        bases = [agent._dish_base(dish["name"]) for dish in cards]
        images = [dish["image"] for dish in cards]
        assert ids and len(ids) == len(set(ids))
        assert len(bases) == len(set(bases)) == len(ids)
        assert len(images) == len(set(images)) == len(ids)
        assert not set(ids) & seen_ids
        assert not set(bases) & seen_bases
        returned = data["dishes"]
        assert {agent._dish_base(dish["name"]) for dish in returned} == set(bases)
        seen_ids.update(ids)
        seen_bases.update(bases)
    else:
        pytest.fail("menu never reported that all of its dishes were already shown")
    assert seen_bases == expected
    assert state["shown_bases"] == expected
    assert state["shown_dishes"] == seen_ids


def test_shown_base_dish_is_not_repeated_at_another_restaurant():
    user = auth.create_user({"diet": "nonveg", "allergens": [],
                             "city": "Bengaluru", "budget": 500},
                            email="dedupe-bases@example.com")
    raw = {"result": shop.search(user, query="dosa", limit=agent.SEARCH_FETCH_LIMIT)}
    state = agent.new_session()
    data = agent._fresh_tool_data("search_restaurants", raw, "I want dosa", state)
    event = agent.card_event("search_restaurants", data, "I want dosa")
    shown = {agent._dish_base(dish["name"]) for dish in event["dishes"]}
    assert shown == {"masala dosa", "mysore masala dosa"}
    # The same search again has nothing new to show.
    again = agent._fresh_tool_data("search_restaurants", raw, "I want dosa", state)
    assert again["already_shown"] is True and again["result"] == []
    # Another South Indian restaurant's menu offers other bases but no dosa variant again.
    row = db.one("SELECT r.id FROM restaurants r JOIN dishes d ON d.restaurant_id=r.id "
                 "WHERE r.city='Bengaluru' AND r.is_open=1 AND r.cuisine='South Indian' "
                 "AND d.name LIKE 'Masala Dosa%' LIMIT 1")
    menu = shop.menu(user, row["id"])
    filtered = agent._fresh_tool_data("get_menu", menu, f"open {menu['name']}", state)
    cards = agent.card_event("get_menu", filtered, f"open {menu['name']}")["dishes"]
    assert cards and not shown & {agent._dish_base(dish["name"]) for dish in cards}
    assert {agent._dish_base(d["name"]) for d in filtered["dishes"]} <= {
        "idli sambar", "medu vada", "rava upma", "lemon rice", "chettinad chicken"}


def test_cards_never_repeat_a_base_dish_or_photo_in_one_batch():
    user = auth.create_user({"diet": "nonveg", "allergens": [],
                             "city": "Bengaluru", "budget": 500},
                            email="dedupe-batch@example.com")
    dataset = {d["id"]: d["image"] for d in json.loads(
        (ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))}

    def assert_cards(cards):
        bases = [agent._dish_base(card["name"]) for card in cards]
        images = [card["image"] for card in cards]
        digests = {hashlib.sha256((ROOT / "web" / path.lstrip("/")).read_bytes()).hexdigest()
                   for path in images}
        assert cards
        assert len(bases) == len(set(bases)), cards
        assert len(images) == len(set(images)) == len(cards), cards
        assert len(digests) == len(cards), cards
        assert all(card["image"] == dataset[card["dish_id"]] for card in cards)

    found = shop.search(user, limit=agent.SEARCH_FETCH_LIMIT)
    # The raw results repeat bases across restaurants; the card batch must not.
    raw_bases = [agent._dish_base(dish["name"])
                 for group in found for dish in group["dishes"]]
    assert len(raw_bases) > len(set(raw_bases))
    search_cards = agent.card_event("search_restaurants", {"result": found}, "surprise me")
    assert_cards(search_cards["dishes"])

    row = db.one("SELECT r.id FROM restaurants r JOIN dishes d ON d.restaurant_id=r.id "
                 "WHERE r.city='Bengaluru' AND r.is_open=1 AND r.cuisine='North Indian' LIMIT 1")
    menu = shop.menu(user, row["id"])
    menu_bases = [agent._dish_base(dish["name"]) for dish in menu["dishes"]]
    assert len(menu_bases) > len(set(menu_bases))
    menu_cards = agent.card_event("get_menu", menu, f"open {menu['name']}")
    assert_cards(menu_cards["dishes"])


def test_run_turn_carries_shown_cards_across_turns(monkeypatch):
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Pune", "budget": 500},
                            email="dedupe-turns@example.com")
    token = auth.issue_token(user)
    agent.sessions.pop(user, None)
    mcp = LocalMCP(user)
    monkeypatch.setattr(agent, "mcp_session", lambda _token: _session(mcp))
    install_fake_model(monkeypatch, [
        tool_turn("search_restaurants", {"limit": 6}),
        text_turn("Here are some safe picks."),
        tool_turn("search_restaurants", {"limit": 6}),
        text_turn("Here are more safe picks."),
    ])
    events = []

    async def emit(event):
        events.append(event)

    import asyncio
    asyncio.run(agent.run_turn(token, user, "anything", emit))
    first_cards = [event for event in events if event["type"] == "cards"]
    assert len(first_cards) == 1
    first = [dish["dish_id"] for dish in first_cards[0]["dishes"]]
    assert len(first) == agent.DISH_CARD_LIMIT
    asyncio.run(agent.run_turn(token, user, "anything else", emit))
    cards = [event for event in events if event["type"] == "cards"]
    assert len(cards) == 2
    second = [dish["dish_id"] for dish in cards[1]["dishes"]]
    assert len(second) == agent.DISH_CARD_LIMIT
    assert not set(first) & set(second)
    # The formatted prompt lists recent shown cards so the model can avoid repeating them.
    state = agent.sessions[user]
    prompt = agent.context(user, shop.view_cart(user), state)
    assert "Cards already shown in this chat" in prompt
    assert f"{first[-1]} " in prompt and f"{second[0]} " in prompt


def test_replace_cart_switches_restaurant_only_when_safe():
    user = auth.create_user({"diet": "nonveg", "allergens": [],
                             "city": "Bengaluru", "budget": 500})
    first, second = open_restaurant_dishes()
    shop.add_to_cart(user, first["dish_id"])
    try:
        shop.add_to_cart(user, second["dish_id"])
    except ShopError as error:
        assert "another restaurant's dishes" in str(error)
    else:
        raise AssertionError("adding a second restaurant's dish should conflict")

    # Unsafe dish fails before the old cart is cleared.
    unsafe = db.one("SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                    "WHERE r.city='Bengaluru' AND d.veg_type='nonveg' "
                    "AND d.allergens LIKE '%\"peanut\"%' LIMIT 1")
    if unsafe is not None:
        allergic = auth.create_user({"diet": "nonveg", "allergens": ["peanut"],
                                     "city": "Bengaluru", "budget": 500})
        shop.add_to_cart(allergic, first["dish_id"])
        try:
            shop.replace_cart(allergic, unsafe["id"])
        except ShopError as error:
            assert "allergen" in str(error)
        else:
            raise AssertionError("unsafe dish should not replace a cart")
        assert [item["dish_id"] for item in shop.view_cart(allergic)["items"]] == [first["dish_id"]]
    assert [item["dish_id"] for item in shop.view_cart(user)["items"]] == [first["dish_id"]]

    for bad in (0, -1, 51, True, "2"):
        try:
            shop.replace_cart(user, second["dish_id"], bad)
        except ShopError as error:
            assert "quantity" in str(error)
        else:
            raise AssertionError(f"bad quantity accepted: {bad!r}")

    replaced = shop.replace_cart(user, second["dish_id"], 2)
    assert replaced["restaurant_id"] == second["restaurant_id"]
    assert [(item["dish_id"], item["quantity"]) for item in replaced["items"]] == [
        (second["dish_id"], 2)]


def test_replace_cart_endpoint_auth_validation_and_payload():
    user = auth.create_user({"diet": "nonveg", "allergens": [],
                             "city": "Bengaluru", "budget": 500},
                            email="replace-api@example.com")
    token = auth.issue_token(user)
    headers = {"Authorization": f"Bearer {token}"}
    first, second = open_restaurant_dishes()
    assert client.post("/api/cart/replace", json={"dish_id": second["dish_id"]}).status_code == 401
    added = client.post("/api/cart/item", headers=headers,
                        json={"dish_id": first["dish_id"], "quantity": 1, "mode": "add"})
    assert added.status_code == 200
    # The existing cart guard still refuses another restaurant (MCP behaviour unchanged).
    conflict = client.post("/api/cart/item", headers=headers,
                           json={"dish_id": second["dish_id"], "quantity": 1, "mode": "add"})
    assert conflict.status_code == 400 and "another restaurant" in conflict.json()["error"]

    bad = client.post("/api/cart/replace", headers=headers, json={"dish_id": "D-NOPE"})
    assert bad.status_code == 400
    assert client.post("/api/cart/replace", headers=headers, content="[]").status_code == 400
    ok = client.post("/api/cart/replace", headers=headers,
                     json={"dish_id": second["dish_id"], "quantity": 1})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["restaurant_id"] == second["restaurant_id"]
    assert body["restaurant_name"] == second["restaurant_name"]
    assert [item["dish_id"] for item in body["items"]] == [second["dish_id"]]


class FakeResult:
    def __init__(self, data=None, error=None):
        self.is_error = error is not None
        self.structured_content = None if self.is_error else data
        self.content = [SimpleNamespace(text=str(error or ""))]


class LocalMCP:
    """Expose the same MCP tool shapes backed by local shop functions for agent tests."""

    TOOLS = ("search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
             "place_order", "track_order", "cancel_order")

    def __init__(self, user_id):
        self.user_id = user_id

    async def list_tools(self):
        return SimpleNamespace(tools=[
            SimpleNamespace(name=name, description=name, input_schema={"type": "object"})
            for name in self.TOOLS])

    async def call_tool(self, name, args):
        try:
            if name == "view_cart":
                data = shop.view_cart(self.user_id)
            elif name == "add_to_cart":
                data = shop.add_to_cart(self.user_id, args.get("dish_id"),
                                        args.get("quantity", 1), args.get("mode", "add"))
            elif name == "preview_order":
                data = shop.preview_order(self.user_id, args.get("max_total"))
            elif name == "search_restaurants":
                data = {"result": shop.search(
                    self.user_id, query=args.get("query", ""), cuisine=args.get("cuisine", ""),
                    veg_only=args.get("veg_only", False), max_price=args.get("max_price"),
                    min_rating=args.get("min_rating", 0), max_eta=args.get("max_eta"),
                    min_spice=args.get("min_spice", 1), limit=args.get("limit", 10))}
            elif name == "get_menu":
                data = shop.menu(self.user_id, args.get("restaurant_id"))
            else:
                return FakeResult(error="tool not supported in test")
            return FakeResult(data=data)
        except ShopError as error:
            return FakeResult(error=str(error))


def install_fake_model(monkeypatch, turns):
    """Script llm.chat with assistant messages and capture tool messages sent back."""
    queue = deque(turns)
    seen_tool_messages = []

    async def chat(messages, tools, on_text):
        seen_tool_messages.extend(m for m in messages if m.get("role") == "tool")
        message = queue.popleft()
        return message, {"prompt_tokens": 0, "completion_tokens": 0}

    monkeypatch.setattr(agent.llm, "chat", chat)
    return seen_tool_messages


def tool_turn(name, args, call_id="call_1"):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"id": call_id, "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)}}]}


def text_turn(text):
    return {"role": "assistant", "content": text}


def test_run_turn_emits_safe_cards_for_search_results(monkeypatch):
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Bengaluru", "budget": 500},
                            email="cards-agent@example.com")
    token = auth.issue_token(user)
    agent.sessions.pop(user, None)
    mcp = LocalMCP(user)
    monkeypatch.setattr(agent, "mcp_session", lambda _token: _session(mcp))
    install_fake_model(monkeypatch, [
        tool_turn("search_restaurants", {"limit": 5}),
        text_turn("Here are some safe picks."),
    ])
    events = []

    async def emit(event):
        events.append(event)

    import asyncio
    asyncio.run(agent.run_turn(token, user, "something spicy", emit))
    cards = [event for event in events if event["type"] == "cards"]
    assert len(cards) == 1
    dishes = cards[0]["dishes"]
    assert 1 <= len(dishes) <= 6
    assert all(dish["image"].startswith("/images/") for dish in dishes)
    assert all(dish["name"] and dish["restaurant"] for dish in dishes)
    # The cards event is sent over the chat stream, not only hidden in the trace.
    tool_index = next(i for i, e in enumerate(events) if e["type"] == "tool" and e["name"] == "search_restaurants")
    card_index = next(i for i, e in enumerate(events) if e["type"] == "cards")
    assert tool_index < card_index


def test_run_turn_recovers_from_restaurant_cart_conflict(monkeypatch):
    user = auth.create_user({"diet": "nonveg", "allergens": [],
                             "city": "Bengaluru", "budget": 500},
                            email="swap-agent@example.com")
    token = auth.issue_token(user)
    first, second = open_restaurant_dishes()
    shop.add_to_cart(user, first["dish_id"])
    agent.sessions.pop(user, None)
    mcp = LocalMCP(user)
    monkeypatch.setattr(agent, "mcp_session", lambda _token: _session(mcp))
    seen = install_fake_model(monkeypatch, [
        tool_turn("add_to_cart", {"dish_id": second["dish_id"]}),
        text_turn("Added it and replaced your previous cart."),
    ])
    events = []

    async def emit(event):
        events.append(event)

    import asyncio
    asyncio.run(agent.run_turn(token, user, f"add {second['dish_name']}", emit))
    add_events = [event for event in events if event["type"] == "tool" and event["name"] == "add_to_cart"]
    assert add_events and add_events[0]["ok"] is True
    swaps = [event for event in events if event["type"] == "cart_swap"]
    assert len(swaps) == 1
    assert swaps[0]["from_restaurant"] == first["restaurant_name"]
    assert swaps[0]["to_restaurant"] == second["restaurant_name"]
    assert swaps[0]["dish_name"] == second["dish_name"]
    assert [item["dish_id"] for item in shop.view_cart(user)["items"]] == [second["dish_id"]]
    # The model receives the add result with a note about the replaced cart.
    assert any("cart_replaced_from" in m["content"] for m in seen)
    assert any(event["type"] == "cart" and [i["dish_id"] for i in event["cart"]["items"]] == [second["dish_id"]]
               for event in events)


def test_rate_limited_turn_rolls_back_pending_budget_and_message(monkeypatch):
    import asyncio

    user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                             "city": "Bengaluru", "budget": 500},
                            email="busy-agent@example.com")
    token = auth.issue_token(user)
    agent.sessions.pop(user, None)
    mcp = LocalMCP(user)
    monkeypatch.setattr(agent, "mcp_session", lambda _token: _session(mcp))
    state = agent.new_session()
    old_pending = {"confirmation_id": "cnf_keep", "total": 450,
                   "needs_high_value_confirmation": False, "items": [],
                   "eta_minutes": 25, "over_default_budget": False}
    state["pending"] = old_pending
    state["budget"] = 500
    state["messages"] = [{"role": "user", "content": "hi"},
                         {"role": "assistant", "content": "hello"}]
    agent.sessions[user] = state

    async def busy_chat(messages, tools, on_text):
        await on_text("Looking that up")
        raise agent.llm.ModelBusy("rate limited")

    monkeypatch.setattr(agent.llm, "chat", busy_chat)
    events = []

    async def emit(event):
        events.append(event)

    with pytest.raises(agent.llm.ModelBusy):
        asyncio.run(agent.run_turn(token, user, "something under 350", emit))
    assert state["pending"] is old_pending
    assert state["budget"] == 500
    assert state["messages"] == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "something under 350"},
        {"role": "assistant", "content": "Looking that up"},
    ]

    async def silent_busy_chat(messages, tools, on_text):
        raise agent.llm.ModelBusy("still rate limited")

    monkeypatch.setattr(agent.llm, "chat", silent_busy_chat)
    with pytest.raises(agent.llm.ModelBusy):
        asyncio.run(agent.run_turn(token, user, "another under 300", emit))
    assert state["messages"][:2] == [{"role": "user", "content": "hi"},
                                     {"role": "assistant", "content": "hello"}]
    assert all("another under 300" not in m["content"] for m in state["messages"][2:])
    assert state["pending"] is old_pending
    assert state["budget"] == 500


def test_chat_endpoint_reports_busy_without_generic_error(monkeypatch):
    user = auth.create_user({"diet": "veg", "allergens": [],
                             "city": "Bengaluru", "budget": 500},
                            email="busy-web@example.com")
    token = auth.issue_token(user)
    headers = {"Authorization": f"Bearer {token}"}

    async def busy(*args, **kwargs):
        raise agent.llm.ModelBusy("model API is rate limited")

    monkeypatch.setattr(agent, "run_turn", busy)
    response = client.post("/api/chat", headers=headers, json={"message": "hi"})
    assert response.status_code == 200
    assert "busy" in response.text.lower()
    assert "Something went wrong" not in response.text

    async def wrapped_busy(*args, **kwargs):
        # The real run_turn talks to MCP through anyio task groups, which wrap a ModelBusy
        # escaping the session in an ExceptionGroup; the route must still show the busy notice.
        raise ExceptionGroup("unhandled errors in a TaskGroup",
                             [ExceptionGroup("inner", [agent.llm.ModelBusy("rate limited")])])

    monkeypatch.setattr(agent, "run_turn", wrapped_busy)
    response = client.post("/api/chat", headers=headers, json={"message": "hi"})
    assert response.status_code == 200
    assert "busy" in response.text.lower()
    assert "Something went wrong" not in response.text

    async def broken(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(agent, "run_turn", broken)
    response = client.post("/api/chat", headers=headers, json={"message": "hi"})
    assert response.status_code == 200
    assert "Something went wrong" in response.text
    assert "secret internal detail" not in response.text


@asynccontextmanager
async def _session(mcp):
    yield mcp
