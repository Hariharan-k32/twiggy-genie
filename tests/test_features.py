"""Tests for the web-app features: location, reorder, meal suggestions, filters and groups."""
import os

os.environ.setdefault("DB_PATH", ":memory:")

import pytest

from app import auth, db, shop
from app.rules import MEAL_KEYWORDS, ShopError

db.init()


def user(**profile):
    return auth.create_user({"diet": "nonveg", "allergens": [], "city": "Bengaluru", **profile})


def city_centre(city):
    return db.one("SELECT AVG(lat) lat, AVG(lng) lng FROM restaurants WHERE city=?", city)


def open_dish(city="Bengaluru"):
    return db.one("SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                  "WHERE r.city=? AND r.is_open LIMIT 1", city)["id"]


# ---------- feature 1: browser location ----------
def test_location_picks_nearest_city_and_clears_cart():
    u = user(city="Bengaluru")
    shop.add_to_cart(u, open_dish("Bengaluru"))
    centre = city_centre("Mumbai")
    result = shop.set_location(u, centre["lat"] + 0.05, centre["lng"] + 0.05)
    assert result["city"] == "Mumbai" and result["city_changed"] and result["cart_cleared"]
    assert shop.view_cart(u)["items"] == []
    assert db.one("SELECT city FROM users WHERE id=?", u)["city"] == "Mumbai"


def test_location_same_city_keeps_cart_and_recalculates_eta():
    u = user(city="Bengaluru")
    shop.add_to_cart(u, open_dish("Bengaluru"))
    before = {(d["dish_id"]): d["eta_minutes"]
              for r in shop.search(u, limit=20) for d in r["dishes"]}
    centre = city_centre("Bengaluru")
    result = shop.set_location(u, centre["lat"] + 0.25, centre["lng"])
    assert result["city"] == "Bengaluru" and not result["city_changed"]
    assert len(shop.view_cart(u)["items"]) == 1
    after = {(d["dish_id"]): d["eta_minutes"]
             for r in shop.search(u, limit=20) for d in r["dishes"]}
    assert any(after[key] != value for key, value in before.items())


def test_location_outside_served_radius_is_rejected_without_changes():
    u = user(city="Bengaluru")
    shop.add_to_cart(u, open_dish("Bengaluru"))
    with pytest.raises(ShopError, match="served city"):
        shop.set_location(u, 0, 0)
    assert db.one("SELECT city FROM users WHERE id=?", u)["city"] == "Bengaluru"
    assert len(shop.view_cart(u)["items"]) == 1
    with pytest.raises(ShopError, match="invalid location"):
        shop.set_location(u, 999, 0)


# ---------- feature 2: "My usual" reorder ----------
def place_one(user_id, dish_id, quantity=1):
    shop.add_to_cart(user_id, dish_id, quantity)
    return shop.place_order(user_id, shop.preview_order(user_id)["confirmation_id"])


def test_reorder_rebuilds_the_last_order():
    u = user()
    order = place_one(u, open_dish())
    result = shop.reorder_last(u)
    assert result["from_order"] == order["order_id"]
    assert [(i["dish_id"], i["quantity"]) for i in result["items"]] == \
           [(i["dish_id"], i["quantity"]) for i in order["items"]]


def test_reorder_rechecks_diet():
    u = user()
    dish = db.one("SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                  "WHERE r.city='Bengaluru' AND r.is_open AND d.veg_type='nonveg' LIMIT 1")["id"]
    place_one(u, dish)
    db.run("UPDATE users SET diet='veg' WHERE id=?", u)
    with pytest.raises(ShopError, match="diet"):
        shop.reorder_last(u)


def test_reorder_rechecks_allergens():
    import json
    u = user()
    dish = db.one("SELECT d.id, d.allergens FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                  "WHERE r.city='Bengaluru' AND r.is_open AND d.allergens<>'[]' LIMIT 1")
    place_one(u, dish["id"])
    db.run("UPDATE users SET allergens=? WHERE id=?", json.dumps([json.loads(dish["allergens"])[0]]), u)
    with pytest.raises(ShopError, match="allergen"):
        shop.reorder_last(u)


def test_reorder_rechecks_open_status():
    u = user()
    dish = db.one("SELECT d.id, d.restaurant_id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                  "WHERE r.city='Bengaluru' AND r.is_open LIMIT 1")
    place_one(u, dish["id"])
    db.run("UPDATE restaurants SET is_open=0 WHERE id=?", dish["restaurant_id"])
    try:
        with pytest.raises(ShopError, match="closed"):
            shop.reorder_last(u)
    finally:
        db.run("UPDATE restaurants SET is_open=1 WHERE id=?", dish["restaurant_id"])


# ---------- feature 4: quick filter chips ----------
def test_quick_filters_apply_each_constraint_and_safety():
    import json
    u = user(diet="veg", allergens=["peanut"], city="Bengaluru")
    for key in ("budget", "fast", "rated", "spicy"):
        result = shop.quick_filter(u, [key])
        assert result["filters"][0]["key"] == key
        for item in result["dishes"]:
            row = db.one("SELECT d.*, r.city, r.is_open, r.rating restaurant_rating FROM dishes d "
                         "JOIN restaurants r ON r.id=d.restaurant_id WHERE d.id=?", item["dish_id"])
            assert row["city"] == "Bengaluru" and row["is_open"] and row["veg_type"] == "veg"
            assert "peanut" not in json.loads(row["allergens"])
            if key == "budget":
                assert item["price"] < 200
            elif key == "fast":
                assert item["eta_minutes"] < 30
            elif key == "rated":
                assert item["rating"] >= 4 and row["restaurant_rating"] >= 4
            elif key == "spicy":
                assert item["spice_level"] >= 4


def test_quick_filters_combine_and_reject_bad_input():
    u = user(city="Bengaluru")
    combined = shop.quick_filter(u, ["budget", "fast", "rated", "spicy"])
    for item in combined["dishes"]:
        assert item["price"] < 200 and item["eta_minutes"] < 30
        assert item["rating"] >= 4 and item["spice_level"] >= 4
    with pytest.raises(ShopError, match="unknown filter"):
        shop.quick_filter(u, ["cheap"])
    with pytest.raises(ShopError, match="at least one"):
        shop.quick_filter(u, [])


def test_quick_filters_show_each_base_dish_once():
    for profile in ({"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
                    {"diet": "nonveg", "allergens": [], "city": "Chennai"}):
        u = user(**profile)
        for keys in (["budget"], ["rated"], ["spicy"], ["budget", "spicy"]):
            result = shop.quick_filter(u, keys)
            bases = [shop._dish_base(item["name"]) for item in result["dishes"]]
            images = [item["image"] for item in result["dishes"]]
            assert bases and len(bases) == len(set(bases)), keys
            assert len(images) == len(set(images)) == len(bases), keys


def test_search_tolerates_common_dish_spelling_variants():
    u = user(diet="nonveg", allergens=["shellfish"], city="Chennai", budget=500)
    expected = {
        "biriyani": "biryani", "briyani": "biryani", "veg biriyani": "veg dum biryani",
        "muttin biriyani": "mutton biryani", "mutton biriyani": "mutton biryani",
        "panner": "paneer", "chilly paneer": "chilli paneer", "idly sambar": "idli sambar",
        "manchuriya": "veg manchurian", "parota": "aloo paratha",
    }
    for query, wanted in expected.items():
        groups = shop.search(u, query=query, max_price=500, limit=50)
        bases = {shop._dish_base(dish["name"]) for group in groups for dish in group["dishes"]}
        assert any(wanted in base for base in bases), (query, wanted, sorted(bases))
        if query in ("biriyani", "briyani"):
            assert bases <= {"egg biryani", "hyderabadi chicken biryani", "mutton biryani",
                             "paneer biryani", "veg dum biryani"}
    # A dish that genuinely does not exist must not be fuzzy-matched to a different dish.
    assert shop.search(u, query="chettinad biriyani", max_price=500, limit=50) == []
    # Shellfish-allergic users still never see shellfish dishes, even via a typo.
    assert shop.search(u, query="prawn masla", limit=50) == []
    assert shop.search(u, query="crab masla", limit=50) == []


def test_meal_word_search_returns_dishes_for_that_meal():
    u = user(diet="nonveg", allergens=[], city="Chennai")
    for meal in ("breakfast", "lunch", "snacks", "dinner"):
        for query in (meal, f"{meal} dish"):
            groups = shop.search(u, query=query, limit=50)
            dishes = [dish for group in groups for dish in group["dishes"]]
            assert dishes, query
            for dish in dishes:
                row = db.one("SELECT d.name, r.cuisine FROM dishes d JOIN restaurants r "
                             "ON r.id=d.restaurant_id WHERE d.id=?", dish["dish_id"])
                haystack = f"{row['name']} {row['cuisine']}".lower()
                assert any(word in haystack for word in MEAL_KEYWORDS[meal]), (query, row)
    breakfast = shop.search(u, query="breakfast", max_price=1000, limit=50)
    assert breakfast and all(dish["price"] <= 1000 for group in breakfast
                             for dish in group["dishes"])


# ---------- feature 3: meal-time suggestions ----------
def test_meal_windows_by_hour():
    from app.rules import meal_for_hour
    assert [meal_for_hour(h) for h in (5, 10, 11, 15, 16, 18, 19, 23, 0, 4)] == \
           ["breakfast", "breakfast", "lunch", "lunch", "snacks", "snacks",
            "dinner", "dinner", "dinner", "dinner"]


# ---------- feature 5: group orders ----------
def group_user(email, **profile):
    return auth.create_user({"diet": "nonveg", "allergens": [], "city": "Bengaluru", **profile},
                            email=email)


def group_restaurant():
    row = db.one("SELECT r.* FROM restaurants r WHERE r.city='Bengaluru' AND r.is_open=1 "
                 "AND EXISTS(SELECT 1 FROM dishes d WHERE d.restaurant_id=r.id AND d.veg_type='nonveg') "
                 "AND EXISTS(SELECT 1 FROM dishes d WHERE d.restaurant_id=r.id AND d.veg_type='veg' "
                 "AND d.allergens LIKE '%\"peanut\"%') ORDER BY r.id LIMIT 1")
    assert row is not None, "catalogue needs a restaurant with non-veg and peanut veg dishes"
    return row


def restaurant_dish(restaurant_id, where):
    row = db.one("SELECT id FROM dishes WHERE restaurant_id=? AND " + where + " ORDER BY id LIMIT 1",
                 restaurant_id)
    assert row is not None, f"no dish matches {where}"
    return row["id"]


def test_group_creates_expiring_share_link_and_members_add_dishes():
    owner = group_user("owner1@example.com")
    friend = group_user("friend1@example.com")
    restaurant = group_restaurant()
    group = shop.create_group(owner, restaurant["id"])
    gid = group["group_id"]
    assert gid.startswith("grp_") and group["share_path"] == f"/g/{gid}"
    assert group["status"] == "OPEN" and not group["expired"]
    assert 0 < group["expires_in_seconds"] <= shop.GROUP_TTL
    assert group["is_owner"] and [m["user_id"] for m in group["members"]] == [owner]
    assert shop.join_group(friend, gid)["is_member"]
    menu = shop.group_menu(friend, gid)
    assert menu["dishes"], "group menu should be non-empty"
    dish = menu["dishes"][0]["dish_id"]
    shop.add_group_item(gid, owner, dish, 1)
    summary = shop.add_group_item(gid, friend, dish, 2)
    assert {m["user_id"] for m in summary["members"]} == {owner, friend}
    assert summary["total"] == 3 * db.one("SELECT price FROM dishes WHERE id=?", dish)["price"]


def test_group_only_owner_can_confirm_and_order_is_created():
    owner = group_user("owner2@example.com")
    friend = group_user("friend2@example.com")
    restaurant = group_restaurant()
    gid = shop.create_group(owner, restaurant["id"])["group_id"]
    shop.join_group(friend, gid)
    menu = shop.group_menu(owner, gid)["dishes"]
    shop.add_group_item(gid, owner, menu[0]["dish_id"], 1)
    shop.add_group_item(gid, friend, menu[1]["dish_id"], 2)
    with pytest.raises(ShopError, match="only the group owner"):
        shop.confirm_group_order(friend, gid)
    confirmed = shop.confirm_group_order(owner, gid)
    assert confirmed["status"] == "CONFIRMED" and confirmed["order_id"]
    order = shop.track_order(owner, confirmed["order_id"])
    assert order["status"] == "PLACED" and len(order["items"]) == 2
    assert order["total"] == confirmed["total"]
    assert {i["added_by"] for i in order["items"]} == {"owner2@example.com", "friend2@example.com"}
    with pytest.raises(ShopError, match="already confirmed"):
        shop.confirm_group_order(owner, gid)


def test_group_order_with_same_dish_from_two_members_reorders_cleanly():
    owner = group_user("owner7@example.com")
    friend = group_user("friend7@example.com")
    restaurant = group_restaurant()
    gid = shop.create_group(owner, restaurant["id"])["group_id"]
    shop.join_group(friend, gid)
    menu = shop.group_menu(owner, gid)["dishes"]
    shared = menu[0]["dish_id"]
    shop.add_group_item(gid, owner, shared, 1)
    shop.add_group_item(gid, friend, shared, 2)
    confirmed = shop.confirm_group_order(owner, gid)
    assert len(confirmed["order"]["items"]) == 2
    rebuilt = shop.reorder_last(owner)
    assert len(rebuilt["items"]) == 1 and rebuilt["items"][0]["dish_id"] == shared
    assert rebuilt["items"][0]["quantity"] == 3


def test_group_high_value_order_needs_second_confirmation():
    owner = group_user("owner6@example.com")
    restaurant = group_restaurant()
    gid = shop.create_group(owner, restaurant["id"])["group_id"]
    menu = shop.group_menu(owner, gid)["dishes"]
    dish = max(menu, key=lambda d: d["price"])
    quantity = min(50, 2001 // dish["price"] + 1)
    summary = shop.add_group_item(gid, owner, dish["dish_id"], quantity)
    assert summary["total"] > 2000
    with pytest.raises(ShopError, match="above"):
        shop.confirm_group_order(owner, gid)
    confirmed = shop.confirm_group_order(owner, gid, confirm_high_value=True)
    assert confirmed["status"] == "CONFIRMED" and confirmed["total"] > 2000


def test_group_link_expires_and_blocks_changes_and_confirmation():
    import time
    owner = group_user("owner3@example.com")
    friend = group_user("friend3@example.com")
    restaurant = group_restaurant()
    gid = shop.create_group(owner, restaurant["id"])["group_id"]
    dish = shop.group_menu(owner, gid)["dishes"][0]["dish_id"]
    shop.add_group_item(gid, owner, dish, 1)
    db.run("UPDATE group_orders SET expires_at=? WHERE id=?", time.time() - 1, gid)
    summary = shop._group_summary(gid, owner)
    assert summary["status"] == "EXPIRED" and summary["expired"] and summary["expires_in_seconds"] == 0
    with pytest.raises(ShopError, match="expired"):
        shop.join_group(friend, gid)
    with pytest.raises(ShopError, match="expired"):
        shop.add_group_item(gid, owner, dish, 1)
    with pytest.raises(ShopError, match="expired"):
        shop.confirm_group_order(owner, gid)


def test_group_applies_every_members_diet_and_allergens():
    owner = group_user("owner4@example.com")
    friend = group_user("friend4@example.com", diet="veg", allergens=["peanut"])
    restaurant = group_restaurant()
    nonveg = restaurant_dish(restaurant["id"], "veg_type='nonveg'")
    peanut_veg = restaurant_dish(restaurant["id"],
                                 "veg_type='veg' AND allergens LIKE '%\"peanut\"%'")
    jain_unfriendly = restaurant_dish(
        restaurant["id"],
        "veg_type='veg' AND jain_friendly=0 AND allergens NOT LIKE '%\"peanut\"%'")

    # A friend cannot join a group that already holds a dish unsafe for their allergen.
    gid = shop.create_group(owner, restaurant["id"])["group_id"]
    shop.add_group_item(gid, owner, peanut_veg, 1)
    with pytest.raises(ShopError, match="cannot join"):
        shop.join_group(friend, gid)
    assert [m["user_id"] for m in shop._group_summary(gid, owner)["members"]] == [owner]

    # Once joined, every dish must be safe for ALL members, whoever tries to add it.
    gid = shop.create_group(owner, restaurant["id"])["group_id"]
    shop.join_group(friend, gid)
    with pytest.raises(ShopError, match="diet"):
        shop.add_group_item(gid, owner, nonveg, 1)
    with pytest.raises(ShopError, match="allergen"):
        shop.add_group_item(gid, owner, peanut_veg, 1)
    menu = shop.group_menu(owner, gid)
    assert all(d["veg_type"] == "veg" for d in menu["dishes"])
    assert menu["hidden_for_group_safety"] > 0
    shop.add_group_item(gid, owner, jain_unfriendly, 1)
    assert shop._group_summary(gid, owner)["issues"] == []

    # If a member's profile changes after items are added, confirmation fails closed.
    db.run("UPDATE users SET diet='jain' WHERE id=?", friend)
    summary = shop._group_summary(gid, owner)
    assert summary["issues"]
    with pytest.raises(ShopError, match="cannot confirm"):
        shop.confirm_group_order(owner, gid)


def test_group_membership_item_ownership_and_restaurant_scope():
    owner = group_user("owner5@example.com")
    friend = group_user("friend5@example.com")
    outsider = group_user("outsider5@example.com")
    restaurant = group_restaurant()
    other = db.one("SELECT id FROM restaurants WHERE city='Bengaluru' AND id<>? LIMIT 1",
                   restaurant["id"])["id"]
    gid = shop.create_group(owner, restaurant["id"])["group_id"]
    dish = restaurant_dish(restaurant["id"], "1=1")
    with pytest.raises(ShopError, match="join the group order first"):
        shop.add_group_item(gid, outsider, dish, 1)
    shop.join_group(friend, gid)
    other_dish = restaurant_dish(other, "1=1")
    with pytest.raises(ShopError, match="not from this group's restaurant"):
        shop.add_group_item(gid, owner, other_dish, 1)
    shop.add_group_item(gid, friend, dish, 1)
    shop.add_group_item(gid, owner, dish, 1)
    # A member cannot remove the owner's line; the owner can remove a member's line.
    with pytest.raises(ShopError, match="only the owner"):
        shop.remove_group_item(gid, friend, dish, member_id=owner)
    result = shop.remove_group_item(gid, owner, dish, member_id=friend)
    assert all(i["member_id"] != friend for i in result["items"])
    with pytest.raises(ShopError, match="item not found"):
        shop.remove_group_item(gid, owner, dish, member_id=friend)


def test_meal_suggestions_are_safe_and_change_with_time():
    u = user(diet="veg", allergens=["peanut", "dairy"], city="Bengaluru", budget=400)
    breakfast = shop.meal_suggestions(u, hour=8)
    dinner = shop.meal_suggestions(u, hour=20)
    assert breakfast["meal"] == "breakfast" and dinner["meal"] == "dinner"
    for result in (breakfast, dinner):
        for item in result["suggestions"]:
            row = db.one("SELECT d.*, r.city, r.is_open FROM dishes d JOIN restaurants r "
                         "ON r.id=d.restaurant_id WHERE d.id=?", item["dish_id"])
            assert row["city"] == "Bengaluru" and row["is_open"]
            assert row["veg_type"] == "veg"
            assert not {"peanut", "dairy"} & set(__import__("json").loads(row["allergens"]))
            assert item["prompt"].startswith("Order ")
