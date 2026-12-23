"""Tests for the five new features (favourites, order ratings, spending insights,
editable profile preferences, group bill split) and for the removal of OTP and demo UPI."""
import os
import time
from pathlib import Path

os.environ.setdefault("DB_PATH", ":memory:")

import pytest
from starlette.testclient import TestClient

from app import auth, db, server, shop
from app.rules import ShopError

ROOT = Path(__file__).resolve().parent.parent
db.init()
client = TestClient(server.app)
PROFILE = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500}
_seq = iter(range(1, 500))


def headers():
    # A fresh client IP per request keeps the per-minute rate limiter out of unit tests.
    n = next(_seq)
    return {"X-Forwarded-For": f"10.88.{n // 250}.{n % 250 + 1}"}


def unique_email(tag):
    return f"{tag}{next(_seq)}@example.com"


def signup_payload(email, **overrides):
    return {"email": email, "password": "correct-horse-1", **PROFILE,
            "address": "12 Test Street", **overrides}


def make_user(**profile):
    return auth.create_user({**PROFILE, **profile})


def user_with_token(**profile):
    profile = {**PROFILE, **profile}
    profile.pop("email", None)
    uid = auth.create_user(profile, email=unique_email("u"))
    return uid, {"Authorization": f"Bearer {auth.issue_token(uid)}"}


def dish_where(where, params=()):
    return db.one("SELECT d.id, d.name FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                  "WHERE r.city='Bengaluru' AND r.is_open AND " + where + " ORDER BY d.id LIMIT 1",
                  *params)


def open_dish_id():
    return dish_where("1=1")["id"]


def mixed_restaurant():
    row = db.one(
        "SELECT r.id FROM restaurants r WHERE r.city='Bengaluru' AND r.is_open=1 "
        "AND EXISTS(SELECT 1 FROM dishes d WHERE d.restaurant_id=r.id AND d.veg_type='veg' "
        "AND d.allergens='[]') "
        "AND EXISTS(SELECT 1 FROM dishes d WHERE d.restaurant_id=r.id AND d.veg_type='nonveg' "
        "AND d.allergens='[]') ORDER BY r.id LIMIT 1")
    assert row is not None, "catalogue needs an open restaurant with safe veg and non-veg dishes"
    return row["id"]


def deliver(order_id):
    db.run("UPDATE orders SET created_at=? WHERE id=?", time.time() - 400, order_id)


def place_dish(uid, dish_id, quantity=1):
    shop.add_to_cart(uid, dish_id, quantity)
    return shop.place_order(uid, shop.preview_order(uid)["confirmation_id"])


# ---------- OTP and demo UPI are really gone; password login returns a token ----------
def test_signup_and_login_return_tokens_without_otp_or_email():
    email = unique_email("direct")
    created = client.post("/api/signup", headers=headers(), json=signup_payload(email))
    assert created.status_code == 200, created.text
    data = created.json()
    assert set(data) == {"token"} and data["token"]
    me = client.get("/api/me", headers={"Authorization": f"Bearer {data['token']}"})
    assert me.status_code == 200 and me.json()["email"] == email

    logged_in = client.post("/api/login", headers=headers(),
                            json={"email": email, "password": "correct-horse-1"})
    assert logged_in.status_code == 200 and logged_in.json()["token"]
    wrong = client.post("/api/login", headers=headers(),
                        json={"email": email, "password": "wrong-password"})
    assert wrong.status_code == 400 and "token" not in wrong.json()
    duplicate = client.post("/api/signup", headers=headers(), json=signup_payload(email))
    assert duplicate.status_code == 400 and "already" in duplicate.json()["error"]


def test_removed_otp_and_payment_endpoints_do_not_exist_and_files_are_gone():
    for path in ("otp.py", "mailer.py", "payments.py"):
        assert not (ROOT / "app" / path).exists(), path
    for method, path in (("post", "/api/otp/verify"), ("post", "/api/otp/resend"),
                         ("get", "/api/orders/1/payment"),
                         ("post", "/api/orders/1/payment/simulate"),
                         ("get", "/api/payments/qr/abc")):
        response = getattr(client, method)(path, headers={"Authorization": "Bearer nope"})
        assert response.status_code in (404, 405), (path, response.status_code)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for gone in ("/api/otp", "/payment", "DEMO_UPI_ID", "OTP_HASH_KEY", "segno", "EMAIL_WEBHOOK"):
        assert gone not in readme, gone


# ---------- feature 8: favourites ----------
def test_favourites_save_list_remove_and_enforce_safety_and_privacy():
    uid, h = user_with_token(diet="veg", allergens=["peanut"])
    safe = dish_where("d.veg_type='veg' AND d.allergens='[]' AND d.jain_friendly=1")
    peanut = dish_where("d.veg_type='veg' AND d.allergens LIKE '%\"peanut\"%'")
    nonveg = dish_where("d.veg_type='nonveg'")

    assert client.get("/api/favourites").status_code == 401
    assert client.post("/api/favourites", json={"dish_id": safe["id"]}).status_code == 401

    saved = client.post("/api/favourites", headers=h, json={"dish_id": safe["id"], "favorite": True})
    assert saved.status_code == 200
    body = saved.json()
    assert body["count"] == 1 and body["unavailable"] == 0
    item = body["favorites"][0]
    assert item["dish_id"] == safe["id"] and item["name"] == safe["name"]
    assert item["available"] is True and item["image"].startswith("/images/")
    assert item["eta_minutes"] >= 0 and item["restaurant"]

    # Unsafe, unknown and malformed favourites are rejected.
    for bad in (peanut["id"], nonveg["id"], "D-NOT-REAL"):
        response = client.post("/api/favourites", headers=h,
                               json={"dish_id": bad, "favorite": True})
        assert response.status_code == 400, bad
    assert client.post("/api/favourites", headers=h,
                       json={"dish_id": safe["id"], "favorite": "yes"}).status_code == 400
    assert client.post("/api/favourites", headers=h, json={"favorite": True}).status_code == 400

    # Saving twice is idempotent; favourites stay private to the owner.
    again = client.post("/api/favourites", headers=h, json={"dish_id": safe["id"], "favorite": True})
    assert again.json()["count"] == 1
    _, other = user_with_token()
    assert client.get("/api/favourites", headers=other).json() == {
        "favorites": [], "count": 0, "unavailable": 0}

    removed = client.post("/api/favourites", headers=h, json={"dish_id": safe["id"], "favorite": False})
    assert removed.status_code == 200 and removed.json()["count"] == 0
    # Removing a non-favourite is harmless.
    assert client.post("/api/favourites", headers=h,
                       json={"dish_id": safe["id"], "favorite": False}).json()["count"] == 0


def test_favourite_is_flagged_unavailable_when_profile_gets_stricter():
    uid, h = user_with_token(diet="veg")
    non_jain = dish_where("d.veg_type='veg' AND d.jain_friendly=0 AND d.allergens='[]'")
    client.post("/api/favourites", headers=h, json={"dish_id": non_jain["id"], "favorite": True})
    changed = client.post("/api/profile", headers=h, json={"diet": "jain"})
    assert changed.status_code == 200
    data = client.get("/api/favourites", headers=h).json()
    assert data["count"] == 1 and data["unavailable"] == 1
    item = data["favorites"][0]
    assert item["available"] is False and "jain" in item["reason"]
    # Adding it from favourites still goes through the same cart guard.
    blocked = client.post("/api/cart/item", headers=h,
                          json={"dish_id": non_jain["id"], "quantity": 1, "mode": "add"})
    assert blocked.status_code == 400 and "diet" in blocked.json()["error"]


# ---------- feature 9: order ratings ----------
def test_order_ratings_require_delivered_own_order_and_can_be_updated():
    uid, h = user_with_token()
    dish_id = open_dish_id()
    order = place_dish(uid, dish_id)

    not_yet = client.post(f"/api/orders/{order['order_id']}/rating", headers=h, json={"stars": 5})
    assert not_yet.status_code == 400 and "delivered" in not_yet.json()["error"]

    deliver(order["order_id"])
    for bad in (0, 6, 4.5, "five", None, True, -1):
        response = client.post(f"/api/orders/{order['order_id']}/rating", headers=h,
                               json={"stars": bad})
        assert response.status_code == 400, bad
    assert client.post(f"/api/orders/{order['order_id']}/rating", headers=h,
                       json={"stars": 4, "note": 123}).status_code == 400

    rated = client.post(f"/api/orders/{order['order_id']}/rating", headers=h,
                        json={"stars": 4, "note": "  Great   food\nthanks "})
    assert rated.status_code == 200
    assert rated.json() == {"order_id": order["order_id"], "stars": 4, "note": "Great food thanks"}

    updated = client.post(f"/api/orders/{order['order_id']}/rating", headers=h,
                          json={"stars": 5, "note": "x" * 200})
    assert updated.status_code == 200
    assert updated.json()["stars"] == 5 and len(updated.json()["note"]) == 140
    assert db.one("SELECT COUNT(*) c FROM order_ratings WHERE order_id=?",
                  order["order_id"])["c"] == 1

    orders = client.get("/api/orders", headers=h).json()["orders"]
    mine = next(o for o in orders if o["order_id"] == order["order_id"])
    assert mine["rating"] == {"stars": 5, "note": "x" * 140}
    assert "payment_status" not in mine and "payment_label" not in mine

    # Other users cannot rate or read the rating; cancelled orders cannot be rated.
    _, other = user_with_token()
    assert client.post(f"/api/orders/{order['order_id']}/rating", headers=other,
                       json={"stars": 1}).status_code == 404
    assert client.get("/api/orders", headers=other).json()["orders"] == []
    assert client.post(f"/api/orders/{order['order_id']}/rating",
                       json={"stars": 3}).status_code == 401

    second = place_dish(uid, dish_id)
    shop.cancel_order(uid, second["order_id"])
    deliver(second["order_id"])
    cancelled = client.post(f"/api/orders/{second['order_id']}/rating", headers=h,
                            json={"stars": 2})
    assert cancelled.status_code == 400 and "delivered" in cancelled.json()["error"]


# ---------- feature 10: spending insights ----------
def test_insights_summarise_only_the_users_non_cancelled_orders():
    uid, h = user_with_token()
    assert client.get("/api/insights").status_code == 401
    empty = client.get("/api/insights", headers=h).json()
    assert empty["orders"] == 0 and empty["total_spent"] == 0 and empty["average_order"] == 0
    assert empty["top_dish"] is None and empty["top_restaurant"] is None
    assert empty["this_month"]["spent"] == 0 and empty["last_30_days"]["orders"] == 0

    mixed = mixed_restaurant()
    veg = dish_where("d.restaurant_id=? AND d.veg_type='veg' AND d.allergens='[]'", (mixed,))
    nonveg = dish_where("d.restaurant_id=? AND d.veg_type='nonveg' AND d.allergens='[]'", (mixed,))
    veg_price = db.one("SELECT price FROM dishes WHERE id=?", veg["id"])["price"]
    nonveg_price = db.one("SELECT price FROM dishes WHERE id=?", nonveg["id"])["price"]

    old = place_dish(uid, veg["id"], 1)
    db.run("UPDATE orders SET created_at=? WHERE id=?", time.time() - 400 * 86400, old["order_id"])
    current = place_dish(uid, nonveg["id"], 2)
    cancelled = place_dish(uid, veg["id"], 1)
    shop.cancel_order(uid, cancelled["order_id"])
    # Another user's orders never leak into these numbers.
    other_uid = make_user()
    place_dish(other_uid, veg["id"], 5)

    other_user, other_h = user_with_token()
    place_dish(other_user, veg["id"], 5)

    data = client.get("/api/insights", headers=h).json()
    total = veg_price + 2 * nonveg_price
    current_only = 2 * nonveg_price
    assert data["orders"] == 2 and data["total_spent"] == total
    assert data["average_order"] == round(total / 2)
    assert data["this_month"]["spent"] == current_only and data["this_month"]["orders"] == 1
    assert data["last_30_days"] == {"orders": 1, "spent": current_only}
    assert data["top_dish"]["name"] == nonveg["name"] and data["top_dish"]["quantity"] == 2
    assert data["top_dish"]["spent"] == current_only
    assert data["top_restaurant"]["restaurant_id"] == mixed and data["top_restaurant"]["spent"] == total
    assert "cancelled" not in data


# ---------- feature 11: editable profile preferences ----------
def test_profile_update_validates_cleans_unsafe_cart_and_never_touches_address():
    uid, h = user_with_token(diet="nonveg")
    mixed = mixed_restaurant()
    veg = dish_where("d.restaurant_id=? AND d.veg_type='veg' AND d.allergens='[]'", (mixed,))
    nonveg = dish_where("d.restaurant_id=? AND d.veg_type='nonveg' AND d.allergens='[]'", (mixed,))
    shop.add_to_cart(uid, veg["id"])
    shop.add_to_cart(uid, nonveg["id"])
    confirmation = shop.preview_order(uid)["confirmation_id"]
    before = db.one("SELECT * FROM users WHERE id=?", uid)

    updated = client.post("/api/profile", headers=h,
                          json={"diet": "veg", "allergens": ["peanuts"], "budget": 750})
    assert updated.status_code == 200, updated.text
    data = updated.json()
    assert data["diet"] == "veg" and data["allergens"] == ["peanut"] and data["budget"] == 750
    assert data["removed_from_cart"] == [nonveg["name"]]
    assert data["city"] == before["city"] and data["address"] == before["address"]

    cart = client.get("/api/cart", headers=h).json()
    assert [i["dish_id"] for i in cart["items"]] == [veg["id"]]
    with pytest.raises(ShopError, match="confirmation"):
        shop.place_order(uid, confirmation)

    after = db.one("SELECT * FROM users WHERE id=?", uid)
    for field in ("city", "address", "lat", "lng", "email"):
        assert after[field] == before[field], field
    me = client.get("/api/me", headers=h).json()
    assert me["diet"] == "veg" and me["allergens"] == ["peanut"] and me["budget"] == 750

    # Allergens may also be sent as a comma-separated string.
    as_string = client.post("/api/profile", headers=h, json={"allergens": "peanut, dairy"})
    assert as_string.status_code == 200 and as_string.json()["allergens"] == ["dairy", "peanut"]

    for bad in ({"city": "Mumbai"}, {"address": "9 Elsewhere"}, {"lat": 1}, {"lng": 1},
                {"email": "new@example.com"}, {}, {"diet": "keto"}, {"budget": 0},
                {"budget": 100001}, {"budget": 10.5}, {"budget": True}, {"budget": "abc"},
                {"allergens": "sesame"}, {"allergens": ["sesame"]}, {"allergens": 5}):
        response = client.post("/api/profile", headers=h, json=bad)
        assert response.status_code == 400, bad
    assert client.post("/api/profile", json={"diet": "veg"}).status_code == 401
    assert client.post("/api/profile", headers=h, content="[]",
                       ).status_code == 400
    unchanged = db.one("SELECT diet, budget, city, address FROM users WHERE id=?", uid)
    assert unchanged["diet"] == "veg" and unchanged["budget"] == 750
    assert unchanged["city"] == before["city"] and unchanged["address"] == before["address"]


# ---------- feature 12: group bill split ----------
def test_group_summary_splits_the_bill_by_member():
    owner = auth.create_user(PROFILE, email=unique_email("splitowner"))
    friend = auth.create_user(PROFILE, email=unique_email("splitfriend"))
    idle = auth.create_user(PROFILE, email=unique_email("splitidle"))
    restaurant = mixed_restaurant()
    group = shop.create_group(owner, restaurant)
    gid = group["group_id"]
    shop.join_group(friend, gid)
    shop.join_group(idle, gid)
    menu = shop.group_menu(owner, gid)["dishes"]
    assert len(menu) >= 2
    first, second = menu[0], menu[1]
    summary = shop.add_group_item(gid, owner, first["dish_id"], 1)
    summary = shop.add_group_item(gid, friend, second["dish_id"], 2)
    shares = {s["user_id"]: s for s in summary["shares"]}
    assert set(shares) == {owner, friend, idle}
    assert shares[owner]["subtotal"] == first["price"] and shares[owner]["items"] == 1
    assert shares[friend]["subtotal"] == 2 * second["price"] and shares[friend]["items"] == 2
    assert shares[idle]["subtotal"] == 0 and shares[idle]["items"] == 0
    assert sum(s["subtotal"] for s in summary["shares"]) == summary["total"]
    assert shares[friend]["email"] == db.one("SELECT email FROM users WHERE id=?", friend)["email"]

    # The split is derived from stored lines, so it stays correct once confirmed.
    confirmed = shop.confirm_group_order(owner, gid)
    final = {s["user_id"]: s["subtotal"] for s in confirmed["shares"]}
    assert final == {owner: first["price"], friend: 2 * second["price"], idle: 0}
    view = client.get(f"/api/groups/{gid}",
                      headers={"Authorization": f"Bearer {auth.issue_token(owner)}"}).json()
    assert {s["user_id"]: s["subtotal"] for s in view["shares"]} == final


# ---------- UI wiring and docs ----------
def test_ui_has_new_features_and_no_otp_or_payment_leftovers():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
    for text in (index, script):
        for gone in ("otpForm", "otpCode", "otp_required", "/api/otp", "payModal", "payQr",
                     "DEMO_PAID", "payment/simulate", "payments/qr", "upi://", "Demo UPI",
                     "Simulate payment"):
            assert gone.lower() not in text.lower(), gone
    assert "otp-" not in css and ".pay-" not in css
    for needed in ('id="profileForm"', 'id="favorites"', 'id="insights"', "salted hash"):
        assert needed in index, needed
    for needed in ("showFavorites", "toggleFavorite", "/api/favourites", "/api/profile",
                   "/api/insights", "/rating", "order-rating", "group-split", "removed_from_cart"):
        assert needed in script, needed
    assert "innerHTML =" not in script and "innerHTML=" not in script
    assert "http://" not in index and "https://" not in index
    assert "segno" not in (ROOT / "requirements.txt").read_text(encoding="utf-8")
