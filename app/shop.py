"""Commerce logic. Every function takes user_id, so users only see their own data."""
import hashlib
import json
import secrets
import time

from app import db
from app.rules import HIGH_VALUE_LIMIT, ShopError, diet_allows, eta_minutes, is_open

CONFIRM_TTL = 300
STAGES = [(0, "PLACED"), (30, "ACCEPTED"), (60, "PREPARING"),
          (150, "OUT_FOR_DELIVERY"), (300, "DELIVERED")]  # seconds after ordering

DISH_SQL = """SELECT d.*, r.name restaurant, r.city, r.cuisine, r.lat, r.lng, r.open_hours,
  r.is_open, r.rating restaurant_rating FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id"""


def _user(user_id: int):
    return db.one("SELECT * FROM users WHERE id=?", user_id)


def _blocked(user, dish) -> str | None:
    """Why this user may not order this dish, or None if they may."""
    clash = set(json.loads(user["allergens"])) & set(json.loads(dish["allergens"]))
    if clash:
        return f"contains your allergen: {', '.join(sorted(clash))}"
    if not diet_allows(user["diet"], dish["veg_type"], dish["jain_friendly"]):
        return f"not allowed on a {user['diet']} diet"
    if dish["city"] != user["city"]:
        return f"not available in {user['city']}"
    if not is_open(dish["is_open"], dish["open_hours"]):
        return "the restaurant is closed"
    return None


def _view(user, dish) -> dict:
    return {
        "dish_id": dish["id"], "name": dish["name"], "price": dish["price"],
        "veg_type": dish["veg_type"], "jain_friendly": bool(dish["jain_friendly"]),
        "spice_level": dish["spice_level"], "allergens": json.loads(dish["allergens"]),
        "rating": dish["rating"],
        "eta_minutes": eta_minutes(dish["prep_minutes"], dish["lat"], dish["lng"],
                                   user["lat"], user["lng"]),
    }


def search(user_id: int, query: str = "", cuisine: str = "", veg_only: bool = False,
           max_price: int | None = None, min_rating: float = 0, max_eta: int | None = None,
           min_spice: int = 1, limit: int = 10) -> list[dict]:
    user = _user(user_id)
    found: dict[str, dict] = {}
    for dish in db.all_rows(DISH_SQL + " WHERE r.city=? ORDER BY d.rating DESC", user["city"]):
        if _blocked(user, dish):
            continue
        item = _view(user, dish)
        if ((query and query.lower() not in f"{dish['name']} {dish['restaurant']}".lower())
                or (cuisine and cuisine.lower() != dish["cuisine"].lower())
                or (veg_only and dish["veg_type"] != "veg")
                or (max_price is not None and dish["price"] > max_price)
                or dish["restaurant_rating"] < min_rating
                or (max_eta is not None and item["eta_minutes"] > max_eta)
                or dish["spice_level"] < min_spice):
            continue
        entry = found.setdefault(dish["restaurant_id"], {
            "restaurant_id": dish["restaurant_id"], "name": dish["restaurant"],
            "cuisine": dish["cuisine"], "rating": dish["restaurant_rating"], "dishes": []})
        if len(entry["dishes"]) < 3:
            entry["dishes"].append(item)
    ranked = sorted(found.values(), key=lambda e: -e["rating"])
    return ranked[: max(1, min(limit, 20))]


def menu(user_id: int, restaurant_id: str) -> dict:
    user = _user(user_id)
    rows = db.all_rows(DISH_SQL + " WHERE r.id=? ORDER BY d.id", restaurant_id)
    if not rows:
        raise ShopError("restaurant not found")
    if not is_open(rows[0]["is_open"], rows[0]["open_hours"]):
        raise ShopError("the restaurant is closed")
    safe = [_view(user, d) for d in rows if not _blocked(user, d)]
    return {"restaurant_id": restaurant_id, "name": rows[0]["restaurant"], "dishes": safe,
            "hidden_for_safety": len(rows) - len(safe)}


def add_to_cart(user_id: int, dish_id: str, quantity: int = 1, mode: str = "add") -> dict:
    """mode='add' increases the quantity; mode='set' replaces it (0 removes)."""
    if mode not in ("add", "set"):
        raise ShopError("mode must be add or set")
    with db.lock:
        row = db.one("SELECT quantity FROM cart WHERE user_id=? AND dish_id=?", user_id, dish_id)
        total = quantity + (row["quantity"] if row and mode == "add" else 0)
        if quantity < 0 or total > 50:
            raise ShopError("quantity must be between 0 and 50")
        if total == 0:
            db.run("DELETE FROM cart WHERE user_id=? AND dish_id=?", user_id, dish_id)
            return view_cart(user_id)
        dish = db.one(DISH_SQL + " WHERE d.id=?", dish_id)
        if dish is None:
            raise ShopError("dish not found")
        reason = _blocked(_user(user_id), dish)
        if reason:
            raise ShopError(f"cannot add {dish['name']}: {reason}")
        other = db.one("SELECT 1 FROM cart c JOIN dishes d ON d.id=c.dish_id "
                       "WHERE c.user_id=? AND d.restaurant_id<>?", user_id, dish["restaurant_id"])
        if other:
            raise ShopError("cart has another restaurant's dishes; remove them first")
        db.run("INSERT OR REPLACE INTO cart VALUES(?,?,?)", user_id, dish_id, total)
        return view_cart(user_id)


def view_cart(user_id: int) -> dict:
    rows = db.all_rows("SELECT c.quantity, d.id, d.name, d.price, d.restaurant_id FROM cart c "
                       "JOIN dishes d ON d.id=c.dish_id WHERE c.user_id=? ORDER BY d.id", user_id)
    items = [{"dish_id": r["id"], "name": r["name"], "price": r["price"],
              "quantity": r["quantity"]} for r in rows]
    return {"restaurant_id": rows[0]["restaurant_id"] if rows else None, "items": items,
            "total": sum(i["price"] * i["quantity"] for i in items)}


def _checked_cart(user_id: int) -> tuple[dict, int, str]:
    """Re-check every rule on the current cart; return cart, ETA and a fingerprint."""
    cart, user = view_cart(user_id), _user(user_id)
    if not cart["items"]:
        raise ShopError("cart is empty")
    etas = []
    for item in cart["items"]:
        dish = db.one(DISH_SQL + " WHERE d.id=?", item["dish_id"])
        reason = _blocked(user, dish)
        if reason:
            raise ShopError(f"{dish['name']}: {reason}")
        etas.append(_view(user, dish)["eta_minutes"])
    snapshot = json.dumps([cart, user["address"], user["lat"], user["lng"]], sort_keys=True)
    return cart, max(etas), hashlib.sha256(snapshot.encode()).hexdigest()


def preview_order(user_id: int, max_total: int | None = None) -> dict:
    with db.lock:
        cart, eta, fingerprint = _checked_cart(user_id)
        if max_total is not None and cart["total"] > max_total:
            raise ShopError(f"total ₹{cart['total']} is above the limit of ₹{max_total}")
        confirmation = "cnf_" + secrets.token_urlsafe(16)
        db.run("INSERT INTO confirmations(id,user_id,cart_hash,total,expires_at) VALUES(?,?,?,?,?)",
               confirmation, user_id, fingerprint, cart["total"], time.time() + CONFIRM_TTL)
    return {**cart, "confirmation_id": confirmation, "eta_minutes": eta,
            "expires_in_seconds": CONFIRM_TTL,
            "needs_high_value_confirmation": cart["total"] > HIGH_VALUE_LIMIT,
            "over_default_budget": cart["total"] > _user(user_id)["budget"]}


def place_order(user_id: int, confirmation_id: str, confirm_high_value: bool = False) -> dict:
    with db.lock:
        row = db.one("SELECT * FROM confirmations WHERE id=? AND user_id=?", confirmation_id, user_id)
        if row is None or row["used"] or row["expires_at"] < time.time():
            raise ShopError("invalid or expired confirmation id; call preview_order again")
        cart, _, fingerprint = _checked_cart(user_id)
        if fingerprint != row["cart_hash"]:
            raise ShopError("cart changed after the preview; call preview_order again")
        if cart["total"] > HIGH_VALUE_LIMIT and not confirm_high_value:
            raise ShopError(f"total ₹{cart['total']} is above ₹{HIGH_VALUE_LIMIT}; ask the user "
                            "again, then pass confirm_high_value=true")
        db.run("UPDATE confirmations SET used=1 WHERE id=?", confirmation_id)
        order_id = db.run(
            "INSERT INTO orders(user_id,restaurant_id,items,total,created_at) VALUES(?,?,?,?,?)",
            user_id, cart["restaurant_id"], json.dumps(cart["items"]), cart["total"], time.time())
        db.run("DELETE FROM cart WHERE user_id=?", user_id)
    return track_order(user_id, order_id)


def track_order(user_id: int, order_id: int) -> dict:
    """The simulator: status is derived from the order's age, so no background job."""
    row = db.one("SELECT * FROM orders WHERE id=? AND user_id=?", order_id, user_id)
    if row is None:
        raise ShopError("order not found")
    age = time.time() - row["created_at"]
    status = "CANCELLED" if row["cancelled"] else [s for t, s in STAGES if age >= t][-1]
    return {"order_id": row["id"], "status": status, "total": row["total"],
            "items": json.loads(row["items"])}


def cancel_order(user_id: int, order_id: int) -> dict:
    with db.lock:
        if track_order(user_id, order_id)["status"] not in ("PLACED", "ACCEPTED"):
            raise ShopError("this order can no longer be cancelled")
        db.run("UPDATE orders SET cancelled=1 WHERE id=? AND user_id=?", order_id, user_id)
        return track_order(user_id, order_id)
