import json
import os

os.environ["DB_PATH"] = ":memory:"

import pytest

from app import auth, db, shop
from app.rules import ShopError

db.init()


def user(**profile):
    return auth.create_user({"diet": "nonveg", "allergens": [], "city": "Bengaluru", **profile})


def dish(where):
    return db.one("SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                  "WHERE r.city='Bengaluru' AND r.is_open AND " + where)["id"]


def test_allergen_and_diet_are_blocked():
    with pytest.raises(ShopError, match="allergen"):
        shop.add_to_cart(user(allergens=["peanuts"]), dish("d.allergens LIKE '%\"peanut\"%'"))
    with pytest.raises(ShopError, match="diet"):
        shop.add_to_cart(user(diet="veg"), dish("d.veg_type='nonveg'"))


def test_search_only_returns_safe_dishes():
    u = user(diet="jain", allergens=["gluten", "dairy"])
    for r in shop.search(u, limit=20):
        for d in r["dishes"]:
            assert d["jain_friendly"] and d["veg_type"] == "veg"
            assert not {"gluten", "dairy"} & set(d["allergens"])


def test_confirmation_is_required_single_use_and_tied_to_cart():
    u = user()
    d = dish("d.price<400")
    shop.add_to_cart(u, d)
    with pytest.raises(ShopError):
        shop.place_order(u, "made-up")
    old = shop.preview_order(u)["confirmation_id"]
    shop.add_to_cart(u, d)
    with pytest.raises(ShopError, match="changed"):
        shop.place_order(u, old)
    new = shop.preview_order(u)["confirmation_id"]
    with pytest.raises(ShopError):
        shop.place_order(user(), new)  # someone else's id
    assert shop.place_order(u, new)["status"] == "PLACED"
    with pytest.raises(ShopError):
        shop.place_order(u, new)


def test_high_value_needs_second_confirmation():
    u = user()
    shop.add_to_cart(u, dish("d.price>=200"), 11)
    cid = shop.preview_order(u)["confirmation_id"]
    with pytest.raises(ShopError, match="above"):
        shop.place_order(u, cid)
    assert shop.place_order(u, cid, confirm_high_value=True)["total"] > 2000


def test_closed_restaurant_and_unknown_allergen():
    closed = db.one("SELECT d.id, r.city FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                    "WHERE NOT r.is_open")
    with pytest.raises(ShopError, match="closed"):
        shop.add_to_cart(user(city=closed["city"]), closed["id"])
    with pytest.raises(ShopError, match="unknown allergen"):
        user(allergens=["sesame"])
