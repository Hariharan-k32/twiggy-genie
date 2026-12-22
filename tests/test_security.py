import pytest

from app import auth, db, shop
from app.agent import BUDGET, YES
from app.rules import ShopError

db.init()
PROFILE = {"diet": "nonveg", "allergens": [], "city": "Pune"}


def test_users_cannot_see_each_others_orders():
    a, b = auth.create_user(PROFILE), auth.create_user(PROFILE)
    dish = db.one("SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                  "WHERE r.city='Pune' AND r.is_open")["id"]
    shop.add_to_cart(a, dish)
    order = shop.place_order(a, shop.preview_order(a)["confirmation_id"])
    for attack in (shop.track_order, shop.cancel_order):
        with pytest.raises(ShopError):
            attack(b, order["order_id"])


def test_bad_input_is_rejected():
    for bad in ({"budget": -1}, {"lat": float("nan")}, {"diet": "x"}, {"city": "' OR 1=1 --"}):
        with pytest.raises(ShopError):
            auth.create_user({**PROFILE, **bad})


def test_yes_must_be_explicit_and_minutes_are_not_a_budget():
    assert YES.fullmatch("Yes please") and not YES.fullmatch("yes but remove the dosa")
    assert not BUDGET.search("arrives within 30 minutes")
    assert BUDGET.search("under ₹300").group(1) == "300"
