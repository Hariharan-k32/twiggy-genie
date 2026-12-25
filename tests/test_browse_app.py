"""Tests for the real browse experience: restaurants, menus, dish search and the
diagnostics that explain empty results without ever offering a blocked dish."""
import json
import os
import re
from pathlib import Path

os.environ.setdefault("DB_PATH", ":memory:")

import pytest
from starlette.testclient import TestClient

from app import agent, auth, db, server, shop
from app.rules import diet_allows

ROOT = Path(__file__).resolve().parent.parent
db.init()
client = TestClient(server.app)

_profiles = {
    "veg_tree_nut_chennai": {"diet": "veg", "allergens": ["tree_nut"],
                             "city": "Chennai", "budget": 200},
    "veg_chennai": {"diet": "veg", "allergens": [], "city": "Chennai", "budget": 500},
    "nonveg_chennai": {"diet": "nonveg", "allergens": [], "city": "Chennai", "budget": 500},
}
_users = {}


def browse_user(tag):
    if tag not in _users:
        _users[tag] = auth.create_user(_profiles[tag], email=f"browse-{tag}@example.com")
    uid = _users[tag]
    return uid, {"Authorization": f"Bearer {auth.issue_token(uid)}"}


def stored_dish(dish_id):
    return db.one(shop.DISH_SQL + " WHERE d.id=?", dish_id)


def test_restaurants_endpoint_lists_open_city_restaurants_with_safe_counts():
    uid, headers = browse_user("veg_tree_nut_chennai")
    response = client.get("/api/restaurants", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["city"] == "Chennai"
    restaurants = data["restaurants"]
    assert data["count"] == len(restaurants) > 0
    assert len(restaurants) == len(shop.list_restaurants(uid))
    for listed in restaurants:
        for field in ("restaurant_id", "name", "cuisine", "rating", "image", "safe_dish_count"):
            assert listed[field] not in (None, ""), field
        assert listed["image"].startswith("/images/")
        assert (ROOT / "web" / listed["image"].lstrip("/")).is_file()
        assert isinstance(listed["safe_dish_count"], int)
    # A veg + tree-nut profile still sees every open restaurant, but the count is honest:
    # some restaurants have zero dishes that fit and say so.
    assert any(r["safe_dish_count"] == 0 for r in restaurants)
    assert any(r["safe_dish_count"] > 0 for r in restaurants)


def test_menu_endpoint_filters_by_diet_and_allergen_and_reports_hidden_count():
    uid, headers = browse_user("veg_tree_nut_chennai")
    restaurants = client.get("/api/restaurants", headers=headers).json()["restaurants"]
    for listed in restaurants:
        menu = client.get(f"/api/restaurants/{listed['restaurant_id']}/menu", headers=headers)
        assert menu.status_code == 200
        data = menu.json()
        assert data["restaurant"]["restaurant_id"] == listed["restaurant_id"]
        assert len(data["dishes"]) == listed["safe_dish_count"]
        total = db.one("SELECT COUNT(*) n FROM dishes WHERE restaurant_id=?",
                       listed["restaurant_id"])["n"]
        assert data["hidden_for_safety"] == total - len(data["dishes"])
        for dish in data["dishes"]:
            row = stored_dish(dish["dish_id"])
            assert diet_allows("veg", row["veg_type"], row["jain_friendly"])
            assert "tree_nut" not in json.loads(row["allergens"])
            assert shop._blocked(db.one("SELECT * FROM users WHERE id=?", uid), row) is None
            assert dish["image"].startswith("/images/")
            assert (ROOT / "web" / dish["image"].lstrip("/")).is_file()
            for field in ("name", "restaurant", "price", "eta_minutes", "rating"):
                assert dish[field] not in (None, ""), field
        if listed["safe_dish_count"] == 0:
            assert data["dishes"] == [] and data["hidden_for_safety"] > 0
    assert client.get("/api/restaurants/NOPE/menu", headers=headers).status_code == 400
    assert client.get("/api/restaurants/NOPE/menu").status_code == 401


def test_browse_search_returns_safe_asked_dishes_and_explains_blocked_ones():
    _, headers = browse_user("veg_tree_nut_chennai")

    burger = client.get("/api/search", params={"q": "burger"}, headers=headers).json()
    assert burger["advice"] is None and len(burger["dishes"]) > 0
    for dish in burger["dishes"]:
        row = stored_dish(dish["dish_id"])
        assert row["veg_type"] == "veg"
        assert "tree_nut" not in json.loads(row["allergens"])
        assert dish["image"].startswith("/images/")

    dum = client.get("/api/search", params={"q": "dum biriyani"}, headers=headers).json()
    assert dum["dishes"] == []
    advice = dum["advice"]
    assert advice["kind"] == "blocked"
    assert "Veg Dum Biryani" in advice["message"] and "tree nut" in advice["message"]
    # A blocked dish can never come back as an "alternative", and every alternative is safe.
    assert all("dum biryani" not in shop._dish_base(a["name"]) for a in advice["alternatives"])
    assert advice["alternatives"]
    for alt in advice["alternatives"]:
        row = stored_dish(alt["dish_id"])
        assert row["veg_type"] == "veg"
        assert "tree_nut" not in json.loads(row["allergens"])

    mutton = client.get("/api/search", params={"q": "muttin biriyani"}, headers=headers).json()
    assert mutton["dishes"] == []
    assert mutton["advice"]["kind"] == "blocked"
    assert "veg diet" in mutton["advice"]["message"]
    assert all(stored_dish(a["dish_id"])["veg_type"] == "veg"
               for a in mutton["advice"]["alternatives"])

    missing = client.get("/api/search", params={"q": "chettinad biriyani"}, headers=headers).json()
    assert missing["dishes"] == [] and missing["advice"]["kind"] == "no_match"
    assert "chettinad biriyani" in missing["advice"]["message"]
    assert client.get("/api/search", params={"q": ""}, headers=headers).json() == {
        "query": "", "city": "Chennai", "dishes": [], "advice": None}
    assert client.get("/api/search", params={"q": "burger"}).status_code == 401


def test_browse_search_works_for_nonveg_profile_and_keeps_typo_tolerance():
    _, headers = browse_user("nonveg_chennai")
    found = client.get("/api/search", params={"q": "muttin biriyani"}, headers=headers).json()
    assert any(shop._dish_base(d["name"]) == "mutton biryani" for d in found["dishes"])
    assert found["advice"] is None
    nothing = client.get("/api/search", params={"q": "chettinad biriyani"}, headers=headers).json()
    assert nothing["dishes"] == [] and nothing["advice"]["kind"] == "no_match"


def test_price_limit_is_explained_with_real_cheapest_price_and_safe_alternatives():
    uid, _ = browse_user("veg_tree_nut_chennai")
    # Without a price limit paneer tikka is found; with the profile's low budget it is not.
    assert shop.search(uid, query="paneer tikka", limit=50) != []
    assert shop.search(uid, query="paneer tikka", max_price=200, limit=50) == []
    advice = shop.explain_search(uid, query="paneer tikka", max_price=200)
    assert advice["kind"] == "price"
    assert "under ₹200" in advice["message"] and "cheapest" in advice["message"].lower()
    assert advice["alternatives"]
    for alt in advice["alternatives"]:
        assert alt["price"] <= 200
        row = stored_dish(alt["dish_id"])
        assert row["veg_type"] == "veg" and "tree_nut" not in json.loads(row["allergens"])


def test_empty_search_note_gives_the_real_reason_and_only_safe_alternatives():
    uid, _ = browse_user("veg_tree_nut_chennai")
    state = agent.new_session()
    raw = {"result": shop.search(uid, query="dum biriyani", limit=agent.SEARCH_FETCH_LIMIT)}
    data = agent._fresh_tool_data("search_restaurants", raw, "dum biriyani", state,
                                  user_id=uid, args={"query": "dum biriyani"})
    assert data["result"] == [] and "already_shown" not in data
    assert "No dishes matched" in data["note"] and "only if you passed max_price" in data["note"]
    assert "tree nut" in data["note"] and "Safe alternatives" in data["note"]
    assert "Veg Dum Biryani" in data["note"]  # named only as the reason it is skipped
    assert agent.card_event("search_restaurants", data, "dum biriyani") is None
    # The listed safe alternatives never include a blocked base dish.
    for alt in shop.explain_search(uid, query="dum biriyani")["alternatives"]:
        assert alt["name"] in data["note"]
        row = stored_dish(alt["dish_id"])
        assert row["veg_type"] == "veg" and "tree_nut" not in json.loads(row["allergens"])

    # When the model needlessly passes the profile budget, the note explains the price.
    state = agent.new_session()
    raw = {"result": shop.search(uid, query="paneer tikka", max_price=200,
                                 limit=agent.SEARCH_FETCH_LIMIT)}
    priced = agent._fresh_tool_data("search_restaurants", raw, "paneer tikka", state,
                                    user_id=uid, args={"query": "paneer tikka", "max_price": 200})
    assert "fits under ₹200" in priced["note"] and "Safe alternatives" in priced["note"]
    # Without user_id the legacy note is unchanged.
    legacy = agent._fresh_tool_data("search_restaurants", raw, "paneer tikka", agent.new_session())
    assert "No dishes matched" in legacy["note"] and "Safe alternatives" not in legacy["note"]


def test_prompt_forbids_invented_dishes_ids_and_unasked_budget_limits():
    assert "Never invent dish names" in agent.PROMPT
    assert "Only pass max_price when the user asks" in agent.PROMPT
    assert "Safe alternatives" in agent.PROMPT
    assert "never mention non-veg for a veg profile" in agent.PROMPT


def test_browse_ui_is_dom_only_and_wired_to_the_new_routes():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")

    for needed in ('id="tabBrowse"', 'id="tabChat"', 'id="browseView"', 'id="browseBody"',
                   'id="browseSearch"', 'id="browseSearchForm"', 'id="browseAskBtn"',
                   'id="chatView"', 'class="main-col"'):
        assert needed in index, needed
    for needed in ("function bindBrowse(", "function setView(", "function loadBrowseRestaurants(",
                   "function openBrowseMenu(", "function runBrowseSearch(", "function refreshBrowse(",
                   'function browseRestaurantCard(', '"/api/restaurants"', "/menu`",
                   '/api/search?q=${encodeURIComponent(query)}', "loadBrowseRestaurants();"):
        assert needed in script, needed
    # Text is still inserted with DOM nodes only, and there are no native browser popups.
    assert "innerHTML =" not in script and "innerHTML=" not in script
    assert not re.search(r"(?<![\w.$])(?:window\.)?(?:confirm|alert|prompt)\s*\(", script)
    assert script.count("confirmDialog({") == 4
    # A restaurant card's "View menu" opens the real menu in the browse view, not a model turn.
    rest_card = script[script.index("function restaurantCard("):script.index("function renderRestaurantsMessage(")]
    assert "setView(\"browse\")" in rest_card
    assert "openBrowseMenu(restaurant.restaurant_id)" in rest_card
    assert "sendMessage(" not in rest_card
    # The new view still uses local images only; index.html keeps no external URLs.
    assert "http://" not in index and "https://" not in index
    assert "createFoodPhoto(" in script and "Representative image" in script
    for cls in (".browse-card", ".browse-grid", ".browse-advice", ".view-tabs", ".view-tab.is-active",
                ".main-col"):
        assert cls in css, cls
    assert re.search(r'/style\.css\?v=\d+"', index) and re.search(r'/app\.js\?v=\d+"', index)
