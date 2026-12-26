"""Commerce logic. Every function takes user_id, so users only see their own data."""
import hashlib
import json
import re
import secrets
import time

from datetime import datetime, timedelta

from app import db
from app.images import dish_image, restaurant_image
from app.rules import (DIETS, HIGH_VALUE_LIMIT, IST, MEAL_KEYWORDS, MEAL_LABELS, ShopError,
                       diet_allows, distance_km, eta_minutes, is_open, meal_for_hour,
                       normalise_allergens)

CONFIRM_TTL = 300
SERVED_RADIUS_KM = 40
GROUP_TTL = 1800  # group share link lives for 30 minutes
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


def nearest_city(lat: float, lng: float) -> dict | None:
    """Nearest served city centre and its distance. City centres come from the catalogue."""
    centres = db.all_rows("SELECT city, AVG(lat) lat, AVG(lng) lng FROM restaurants GROUP BY city")
    best = None
    for row in centres:
        km = distance_km(lat, lng, row["lat"], row["lng"])
        if best is None or km < best["distance_km"]:
            best = {"city": row["city"], "distance_km": km}
    if best:
        best["distance_km"] = round(best["distance_km"], 1)
    return best


def set_location(user_id: int, lat: float, lng: float) -> dict:
    """Pin the user to their real coordinates, but only inside a served city's 40 km radius.
    A city change clears the cart because dishes are city-specific. Address is never touched."""
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        raise ShopError("invalid location") from None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ShopError("invalid location")
    user = _user(user_id)
    best = nearest_city(lat, lng)
    if best is None or best["distance_km"] > SERVED_RADIUS_KM:
        raise ShopError(f"no served city within {SERVED_RADIUS_KM} km; keeping {user['city']}")
    changed = best["city"].lower() != user["city"].lower()
    with db.lock:
        cleared = 0
        if changed:
            cleared = sum(i["quantity"] for i in view_cart(user_id)["items"])
            db.run("DELETE FROM cart WHERE user_id=?", user_id)
            db.run("DELETE FROM confirmations WHERE user_id=?", user_id)
        db.run("UPDATE users SET city=?, lat=?, lng=? WHERE id=?",
               best["city"], lat, lng, user_id)
    return {"city": best["city"], "previous_city": user["city"], "distance_km": best["distance_km"],
            "city_changed": changed, "cart_cleared": changed, "cleared_items": cleared}


def _view(user, dish) -> dict:
    return {
        "dish_id": dish["id"], "name": dish["name"], "price": dish["price"],
        "veg_type": dish["veg_type"], "jain_friendly": bool(dish["jain_friendly"]),
        "spice_level": dish["spice_level"], "allergens": json.loads(dish["allergens"]),
        "rating": dish["rating"],
        "eta_minutes": eta_minutes(dish["prep_minutes"], dish["lat"], dish["lng"],
                                   user["lat"], user["lng"]),
    }


# Common spellings and typos for dishes in the catalogue (the model passes user typos through).
QUERY_ALIASES = {
    "biriyani": "biryani", "biriyanis": "biryani", "briyani": "biryani", "briyanis": "biryani",
    "parota": "paratha", "parotas": "paratha", "porotta": "paratha",
    "samber": "sambar", "sambhar": "sambar", "channa": "chole", "chana": "chole",
    "muttin": "mutton", "panner": "paneer", "chilly": "chilli",
    "manchuriya": "manchurian",
}


def _search_needle(query: str) -> str:
    """A simple plural ("burgers", "dosas") should also match the singular dish name."""
    return (query[:-1] if len(query) > 3 and query.endswith("s")
            and not query.endswith("ss") else query)


def _normalise_query(query: str) -> str:
    """Lowercase/collapse spaces and fold known dish spelling variants."""
    words = " ".join(str(query or "").strip().lower().split()).split()
    return " ".join(QUERY_ALIASES.get(word, word) for word in words)


def _within_edits(a: str, b: str, limit: int) -> bool:
    """True when Levenshtein distance between short words is at most limit."""
    if abs(len(a) - len(b)) > limit:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            current[j] = min(prev[j] + 1, current[j - 1] + 1,
                             prev[j - 1] + (0 if ca == cb else 1))
        prev = current
    return prev[-1] <= limit


def _token_matches(word: str, text_words: list[str], text: str) -> bool:
    if word in text:
        return True
    for token in text_words:
        if word == token:
            return True
        # Tolerate one typing slip on normal words and two on long words
        # ("muttin" -> "mutton", "panner" -> "paneer", "hyderbadi" -> "hyderabadi").
        if len(word) >= 4 and len(token) >= 4:
            limit = 2 if max(len(word), len(token)) >= 8 else 1
            if _within_edits(word, token, limit):
                return True
    return False


def _search_match(query: str, needle: str, text: str) -> bool:
    """Whole-phrase, singular, all-words or small-typo match (so "veg biriyani" finds Veg Dum Biryani)."""
    if query in text or needle in text:
        return True
    words = [_search_needle(word) for word in query.split() if word]
    if not words:
        return False
    text_words = re.findall(r"[a-z0-9]+", text)
    return all(_token_matches(word, text_words, text) for word in words)


def _dish_base(name: str) -> str:
    """Base dish name without a variant suffix; used to avoid repeating the same dish."""
    return str(name or "").split(" (", 1)[0].strip().lower()


MEAL_WORDS = {"breakfast", "lunch", "dinner", "snacks", "snack"}
MEAL_FILLER = {"a", "an", "any", "dish", "dishes", "food", "foods", "for", "item", "items",
               "meal", "meals", "option", "options", "something", "some"}


def _search_meal(query: str) -> str | None:
    """Map a pure meal-word query ("breakfast", "breakfast dish") to a meal window."""
    words = query.split()
    meals = [w for w in words if w in MEAL_WORDS]
    if not meals or any(w not in MEAL_WORDS and w not in MEAL_FILLER for w in words):
        return None
    return "snacks" if "snack" in meals else meals[0]


def _matches_meal(dish, meal: str) -> bool:
    haystack = f"{dish['name']} {dish['cuisine']}".lower()
    return any(word in haystack for word in MEAL_KEYWORDS[meal])


def search(user_id: int, query: str = "", cuisine: str = "", veg_only: bool = False,
           max_price: int | None = None, min_rating: float = 0, max_eta: int | None = None,
           min_spice: int = 1, limit: int = 10) -> list[dict]:
    user = _user(user_id)
    found: dict[str, dict] = {}
    query = _normalise_query(query)
    needle = _search_needle(query)
    meal = _search_meal(query)
    dish_hits, name_hits = [], []
    for dish in db.all_rows(DISH_SQL + " WHERE r.city=? ORDER BY d.rating DESC", user["city"]):
        if _blocked(user, dish):
            continue
        if ((cuisine and cuisine.lower() != dish["cuisine"].lower())
                or (veg_only and dish["veg_type"] != "veg")
                or (max_price is not None and dish["price"] > max_price)
                or dish["restaurant_rating"] < min_rating
                or dish["spice_level"] < min_spice):
            continue
        item = _view(user, dish)
        if max_eta is not None and item["eta_minutes"] > max_eta:
            continue
        if meal is not None:
            # Meal words like "breakfast" are not dish names: match the meal's dish keywords.
            if _matches_meal(dish, meal):
                dish_hits.append((dish, item))
        elif not query or _search_match(query, needle, dish["name"].lower()):
            dish_hits.append((dish, item))
        elif _search_match(query, needle, dish["restaurant"].lower()):
            # Restaurant-name matches are only a fallback: a search for "dosa" should not
            # return an unrelated dish just because a restaurant is called "Dosa House".
            name_hits.append((dish, item))
    rows = dish_hits if dish_hits or not query else name_hits
    for dish, item in rows:
        entry = found.setdefault(dish["restaurant_id"], {
            "restaurant_id": dish["restaurant_id"], "name": dish["restaurant"],
            "cuisine": dish["cuisine"], "rating": dish["restaurant_rating"], "dishes": []})
        base = _dish_base(dish["name"])
        if len(entry["dishes"]) < 3 and base not in entry.setdefault("_bases", set()):
            entry["_bases"].add(base)
            entry["dishes"].append(item)
    for entry in found.values():
        entry.pop("_bases", None)
    ranked = sorted(found.values(), key=lambda e: -e["rating"])
    return ranked[: max(1, min(limit, 50))]


def _browse_dish(user, dish) -> dict:
    """A safe dish shaped for the web food cards (same fields as search + photo)."""
    item = _view(user, dish)
    item.update({
        "restaurant": dish["restaurant"], "restaurant_id": dish["restaurant_id"],
        "cuisine": dish["cuisine"],
        "image": dish_image(dish["name"], dish["veg_type"], dish["image"]),
    })
    return item


def _title_base(base: str) -> str:
    return " ".join(word[:1].upper() + word[1:] for word in base.split())


def _safe_alternatives(user, rows, exclude_bases, limit=4, cuisine=None, max_price=None,
                       veg_only=False, min_rating=0, max_eta=None, min_spice=1) -> list[dict]:
    """Up to `limit` dishes the profile can really eat, one per base dish, never blocked ones."""
    picks, seen = [], set()
    preferred = (cuisine or "").lower()
    ordered = sorted(rows, key=lambda d: (0 if preferred and d["cuisine"].lower() == preferred else 1,
                                          -d["rating"]))
    for dish in ordered:
        base = _dish_base(dish["name"])
        if base in exclude_bases or base in seen or _blocked(user, dish):
            continue
        if veg_only and dish["veg_type"] != "veg":
            continue
        if max_price is not None and dish["price"] > max_price:
            continue
        if dish["restaurant_rating"] < min_rating or dish["spice_level"] < min_spice:
            continue
        item = _browse_dish(user, dish)
        if max_eta is not None and item["eta_minutes"] > max_eta:
            continue
        seen.add(base)
        picks.append(item)
        if len(picks) == limit:
            break
    return picks


def explain_search(user_id: int, query: str = "", cuisine: str = "", veg_only: bool = False,
                   max_price: int | None = None, min_rating: float = 0,
                   max_eta: int | None = None, min_spice: int = 1) -> dict:
    """Explain why a search matched nothing and offer genuinely safe alternatives.

    Web/agent helper only: the MCP search output is unchanged. _blocked runs before every
    other check, so a blocked dish can never appear in the explanation's alternatives.
    """
    user = _user(user_id)
    city = user["city"]
    shown_query = " ".join(str(query or "").strip().split())[:80]
    q = _normalise_query(shown_query)
    rows = db.all_rows(DISH_SQL + " WHERE r.city=? ORDER BY d.rating DESC", city)
    if not q:
        return {"query": "", "city": city, "kind": "empty",
                "message": "Type a dish or restaurant name to search.",
                "alternatives": _safe_alternatives(user, rows, set())}
    needle, meal = _search_needle(q), _search_meal(q)
    blocked, price, other, matched_bases = [], [], [], set()
    for dish in rows:
        matched = (_matches_meal(dish, meal) if meal is not None
                   else _search_match(q, needle, dish["name"].lower()))
        if not matched:
            continue
        matched_bases.add(_dish_base(dish["name"]))
        reason = _blocked(user, dish)
        if reason:
            blocked.append((dish, reason))
            continue
        if cuisine and cuisine.lower() != dish["cuisine"].lower():
            other.append((dish, f"is {dish['cuisine']} cuisine, not {cuisine}"))
            continue
        if veg_only and dish["veg_type"] != "veg":
            other.append((dish, "is not vegetarian"))
            continue
        if max_price is not None and dish["price"] > max_price:
            price.append(dish)
            continue
        if dish["restaurant_rating"] < min_rating:
            other.append((dish, f"is rated {dish['restaurant_rating']}, below {min_rating}"))
            continue
        if dish["spice_level"] < min_spice:
            other.append((dish, f"has spice level {dish['spice_level']}, below {min_spice}"))
            continue
        item = _view(user, dish)
        if max_eta is not None and item["eta_minutes"] > max_eta:
            other.append((dish, f"takes about {item['eta_minutes']} min, over {max_eta} min"))
    parts, kind, cuisines = [], "no_match", []
    label = lambda reason: reason.replace("_", " ")

    def clauses(items):
        grouped = {}
        for dish, reason in items:
            grouped.setdefault((_dish_base(dish["name"]), label(reason)), 0)
            grouped[(_dish_base(dish["name"]), label(reason))] += 1
        return [(base, reason) for base, reason in sorted(grouped)]

    if blocked:
        grouped = {}
        for dish, reason in blocked:
            grouped.setdefault(_dish_base(dish["name"]), set()).add(label(reason))
        parts.append("; ".join(
            f"{_title_base(base)} matches \"{shown_query}\" but is skipped for your profile: "
            f"{', '.join(sorted(reasons))}" for base, reasons in grouped.items()) + ".")
        kind = "blocked"
        cuisines += [dish["cuisine"] for dish, _ in blocked]
    if price:
        cheapest = min(price, key=lambda d: d["price"])
        parts.append(f"No {q} fits under ₹{max_price}: the cheapest match is {cheapest['name']} "
                     f"at ₹{cheapest['price']} from {cheapest['restaurant']}.")
        if kind == "no_match":
            kind = "price"
        cuisines += [dish["cuisine"] for dish in price]
    if other:
        parts.append("; ".join(f"{_title_base(base)} {reason}" for base, reason in clauses(other)) + ".")
        if kind == "no_match":
            kind = "filters"
        cuisines += [dish["cuisine"] for dish, _ in other]
    exclude = set(matched_bases) if parts else set()
    if not parts:
        open_rows = db.all_rows("SELECT id, name, cuisine, is_open, open_hours FROM restaurants "
                                "WHERE city=? ORDER BY rating DESC", city)
        restaurants = [r for r in open_rows if is_open(r["is_open"], r["open_hours"])
                       and _search_match(q, needle, r["name"].lower())]
        for r in restaurants:
            r_dishes = [d for d in rows if d["restaurant_id"] == r["id"]]
            if any(not _blocked(user, d) for d in r_dishes):
                continue
            reasons = []
            for d in r_dishes:
                reason = _blocked(user, d)
                if reason and label(reason) not in reasons:
                    reasons.append(label(reason))
            detail = ", ".join(reasons[:2]) if reasons else "no safe dishes"
            parts.append(f"{r['name']} is in {city}, but none of its dishes fit your profile ({detail})")
            cuisines.append(r["cuisine"])
    if not parts:
        parts.append(f"Nothing named \"{shown_query}\" is on any open menu or restaurant list in {city}.")
    alternatives = _safe_alternatives(user, rows, exclude, cuisine=cuisines[0] if cuisines else None,
                                      max_price=max_price, veg_only=veg_only,
                                      min_rating=min_rating, max_eta=max_eta, min_spice=min_spice)
    return {"query": shown_query, "city": city, "kind": kind, "message": " ".join(parts),
            "alternatives": alternatives}


def browse_search(user_id: int, query: str = "", limit: int = 24) -> dict:
    """Dish/restaurant search for the web app (no model involved)."""
    user = _user(user_id)
    shown = " ".join(str(query or "").strip().split())[:80]
    if not shown:
        return {"query": "", "city": user["city"], "dishes": [], "advice": None}
    dishes, seen = [], set()
    for group in search(user_id, query=shown, limit=50):
        for item in group["dishes"]:
            if item["dish_id"] in seen:
                continue
            seen.add(item["dish_id"])
            stored = db.one("SELECT image FROM dishes WHERE id=?", item["dish_id"])
            dishes.append({**item, "restaurant": group["name"], "restaurant_id": group["restaurant_id"],
                           "image": dish_image(item["name"], item["veg_type"],
                                               stored["image"] if stored else None)})
    advice = None if dishes else explain_search(user_id, shown)
    return {"query": shown, "city": user["city"], "dishes": dishes[:max(1, min(limit, 48))],
            "advice": advice}


def browse_menu(user_id: int, restaurant_id: str) -> dict:
    """One restaurant's safe, priced dishes with photos for the web menu page."""
    user = _user(user_id)
    restaurant = db.one("SELECT id, name, cuisine, rating, city, is_open, open_hours, image "
                        "FROM restaurants WHERE id=?", restaurant_id)
    dishes = db.all_rows(DISH_SQL + " WHERE r.id=? ORDER BY d.id", restaurant_id)
    if restaurant is None or not dishes:
        raise ShopError("restaurant not found")
    if not is_open(dishes[0]["is_open"], dishes[0]["open_hours"]):
        raise ShopError("the restaurant is closed")
    safe = [_browse_dish(user, d) for d in dishes if not _blocked(user, d)]
    safe.sort(key=lambda item: (-item["rating"], item["name"].lower()))
    return {
        "restaurant": {"restaurant_id": restaurant["id"], "name": restaurant["name"],
                       "cuisine": restaurant["cuisine"], "rating": restaurant["rating"],
                       "city": restaurant["city"],
                       "image": restaurant_image(restaurant["cuisine"], restaurant["image"])},
        "dishes": safe, "hidden_for_safety": len(dishes) - len(safe),
    }


def meal_suggestions(user_id: int, hour: int | None = None) -> dict:
    """Safe dish ideas for the current IST meal window, ranked by rating."""
    user = _user(user_id)
    meal = meal_for_hour(datetime.now(IST).hour if hour is None else hour)
    keywords = MEAL_KEYWORDS[meal]
    rows = db.all_rows(DISH_SQL + " WHERE r.city=? ORDER BY d.rating DESC", user["city"])
    picks, seen = [], set()
    for dish in rows:
        if _blocked(user, dish):
            continue
        haystack = f"{dish['name']} {dish['cuisine']}".lower()
        if not any(word in haystack for word in keywords):
            continue
        base = _dish_base(dish["name"])
        if base in seen:
            continue
        seen.add(base)
        view = _view(user, dish)
        picks.append({"dish_id": dish["id"], "name": dish["name"], "price": dish["price"],
                      "restaurant": dish["restaurant"], "rating": dish["rating"],
                      "spice_level": dish["spice_level"], "eta_minutes": view["eta_minutes"],
                      "image": dish_image(dish["name"], dish["veg_type"], dish["image"]),
                      "prompt": f"Order {dish['name']} from {dish['restaurant']} for {meal}"})
        if len(picks) == 4:
            break
    label = MEAL_LABELS[meal]
    return {"meal": meal, "label": label, "suggestions": picks,
            "surprise_prompt": f"Surprise me with a {meal} dish under ₹{user['budget']}"}


QUICK_FILTERS = {
    "budget": {"label": "Under ₹200", "max_price": 200},
    "fast": {"label": "Under 30 min", "max_eta": 30},
    "rated": {"label": "Rating 4+", "min_rating": 4.0},
    "spicy": {"label": "Spicy", "min_spice": 4},
}


def quick_filter(user_id: int, keys: list[str]) -> dict:
    """Safe dishes matching the chosen quick-filter chips. All chips are combined (AND)."""
    keys = [k.strip().lower() for k in keys if k and k.strip()]
    unknown = [k for k in keys if k not in QUICK_FILTERS]
    if unknown:
        raise ShopError(f"unknown filter: {', '.join(unknown)}")
    if not keys:
        raise ShopError("choose at least one filter")
    limits = {"max_price": None, "max_eta": None, "min_rating": 0, "min_spice": 1}
    for key in keys:
        for field, value in QUICK_FILTERS[key].items():
            if field in limits:
                limits[field] = value
    # One card per base dish: never show Veg Burger or Chicken Burger at several restaurants.
    picks, seen_bases = [], set()
    for group in search(user_id, max_price=limits["max_price"], min_rating=limits["min_rating"],
                        max_eta=limits["max_eta"], min_spice=limits["min_spice"], limit=20):
        for item in group["dishes"]:
            base = _dish_base(item["name"])
            if base in seen_bases:
                continue
            # "Under" is strict: price < 200 and ETA < 30 (search itself allows equality).
            if limits["max_price"] is not None and item["price"] >= limits["max_price"]:
                continue
            if limits["max_eta"] is not None and item["eta_minutes"] >= limits["max_eta"]:
                continue
            if item["rating"] < limits["min_rating"]:
                continue
            seen_bases.add(base)
            stored = db.one("SELECT image FROM dishes WHERE id=?", item["dish_id"])
            picks.append({**item, "restaurant": group["name"],
                          "image": dish_image(item["name"], item["veg_type"],
                                              stored["image"] if stored else None)})
            if len(picks) == 8:
                break
        if len(picks) == 8:
            break
    return {"filters": [{"key": k, "label": QUICK_FILTERS[k]["label"]} for k in keys],
            "dishes": picks}


# ---------- favourites (feature 8) ----------
def list_favorites(user_id: int) -> dict:
    """Saved dishes, each re-checked against the current profile so unsafe ones are flagged."""
    user = _user(user_id)
    rows = db.all_rows(
        "SELECT f.created_at, d.*, r.name restaurant, r.city, r.cuisine, r.lat, r.lng, "
        "r.open_hours, r.is_open, r.rating restaurant_rating FROM favorites f "
        "JOIN dishes d ON d.id=f.dish_id JOIN restaurants r ON r.id=d.restaurant_id "
        "WHERE f.user_id=? ORDER BY f.created_at DESC, d.name", user_id)
    items = []
    for dish in rows:
        reason = _blocked(user, dish)
        item = {"dish_id": dish["id"], "name": dish["name"], "price": dish["price"],
                "veg_type": dish["veg_type"], "restaurant": dish["restaurant"],
                "rating": dish["rating"], "spice_level": dish["spice_level"],
                "image": dish_image(dish["name"], dish["veg_type"], dish["image"]),
                "available": reason is None}
        if reason is None:
            item["eta_minutes"] = _view(user, dish)["eta_minutes"]
        else:
            item["reason"] = reason
        items.append(item)
    return {"favorites": items, "count": len(items),
            "unavailable": sum(1 for item in items if not item["available"])}


def set_favorite(user_id: int, dish_id: str, favorite: bool = True) -> dict:
    """Save or remove a dish. Saving requires the dish to be safe for the user right now."""
    dish_id = str(dish_id)
    if not isinstance(favorite, bool):
        raise ShopError("favorite must be true or false")
    if favorite:
        dish = db.one(DISH_SQL + " WHERE d.id=?", dish_id)
        if dish is None:
            raise ShopError("dish not found")
        reason = _blocked(_user(user_id), dish)
        if reason:
            raise ShopError(f"cannot save {dish['name']}: {reason}")
        with db.lock:
            if db.one("SELECT 1 FROM favorites WHERE user_id=? AND dish_id=?", user_id, dish_id) is None:
                db.run("INSERT INTO favorites(user_id,dish_id,created_at) VALUES(?,?,?)",
                       user_id, dish_id, time.time())
    else:
        with db.lock:
            db.run("DELETE FROM favorites WHERE user_id=? AND dish_id=?", user_id, dish_id)
    return list_favorites(user_id)


# ---------- order ratings (feature 9) ----------
def rate_order(user_id: int, order_id: int, stars, note: str = "") -> dict:
    """Rate one of the user's own delivered orders (1-5 stars, optional short note)."""
    order = track_order(user_id, order_id)
    if order["status"] != "DELIVERED":
        raise ShopError("you can rate an order once it is delivered")
    if isinstance(stars, bool):
        raise ShopError("stars must be a whole number from 1 to 5")
    try:
        value = float(stars)
    except (TypeError, ValueError):
        raise ShopError("stars must be a whole number from 1 to 5") from None
    if not value.is_integer() or not 1 <= value <= 5:
        raise ShopError("stars must be a whole number from 1 to 5")
    stars = int(value)
    if note is None:
        note = ""
    if not isinstance(note, str):
        raise ShopError("note must be text")
    note = " ".join(note.split())[:140]
    now = time.time()
    with db.lock:
        existing = db.one("SELECT 1 FROM order_ratings WHERE order_id=? AND user_id=?", order_id, user_id)
        if existing:
            db.run("UPDATE order_ratings SET stars=?, note=?, created_at=? WHERE order_id=? AND user_id=?",
                   stars, note, now, order_id, user_id)
        else:
            db.run("INSERT INTO order_ratings(order_id,user_id,stars,note,created_at) VALUES(?,?,?,?,?)",
                   order_id, user_id, stars, note, now)
    return {"order_id": order["order_id"], "stars": stars, "note": note}


# ---------- spending insights (feature 10) ----------
def insights(user_id: int) -> dict:
    """Spending summary computed only from the user's own non-cancelled orders."""
    rows = db.all_rows("SELECT id, restaurant_id, items, total, created_at FROM orders "
                       "WHERE user_id=? AND cancelled=0 ORDER BY id", user_id)
    names = {r["id"]: r["name"] for r in db.all_rows("SELECT id, name FROM restaurants")}
    now = datetime.now(IST)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    recent_start = (now - timedelta(days=30)).timestamp()
    total = sum(r["total"] for r in rows)
    month = [r for r in rows if r["created_at"] >= month_start]
    recent = [r for r in rows if r["created_at"] >= recent_start]
    dish_qty: dict[str, int] = {}
    dish_spend: dict[str, int] = {}
    by_restaurant: dict[str, dict] = {}
    for row in rows:
        rid = row["restaurant_id"]
        entry = by_restaurant.setdefault(rid, {"restaurant_id": rid, "name": names.get(rid, rid),
                                               "orders": 0, "spent": 0})
        entry["orders"] += 1
        entry["spent"] += row["total"]
        for item in json.loads(row["items"]):
            name = str(item.get("name", item.get("dish_id", "Dish")))
            quantity = int(item.get("quantity", 0))
            dish_qty[name] = dish_qty.get(name, 0) + quantity
            dish_spend[name] = dish_spend.get(name, 0) + int(item.get("price", 0)) * quantity
    top_dish = None
    if dish_qty:
        name = max(dish_qty, key=lambda n: (dish_qty[n], dish_spend[n], n))
        top_dish = {"name": name, "quantity": dish_qty[name], "spent": dish_spend[name]}
    top_restaurant = None
    if by_restaurant:
        top_restaurant = max(by_restaurant.values(),
                             key=lambda r: (r["spent"], r["orders"], r["name"]))
    return {
        "orders": len(rows), "total_spent": total,
        "average_order": round(total / len(rows)) if rows else 0,
        "this_month": {"month": now.strftime("%B %Y"), "orders": len(month),
                       "spent": sum(r["total"] for r in month)},
        "last_30_days": {"orders": len(recent), "spent": sum(r["total"] for r in recent)},
        "top_dish": top_dish, "top_restaurant": top_restaurant,
    }


# ---------- editable profile preferences (feature 11) ----------
PROFILE_FIELDS = {"diet", "allergens", "budget"}


def update_profile(user_id: int, updates: dict) -> dict:
    """Edit diet, allergens and per-order budget only. City changes go through set_location
    (browser geolocation) and the address cannot be changed here. Stricter preferences
    remove cart lines that are no longer safe and invalidate pending previews."""
    if not isinstance(updates, dict) or not updates:
        raise ShopError("nothing to update")
    unknown = sorted(set(updates) - PROFILE_FIELDS)
    if unknown:
        raise ShopError("only diet, allergens and budget can be edited here")
    row = _user(user_id)
    if row is None:
        raise ShopError("user not found")
    user = dict(row)
    diet, allergens, budget = user["diet"], json.loads(user["allergens"] or "[]"), user["budget"]
    if "diet" in updates:
        if updates["diet"] not in DIETS:
            raise ShopError(f"diet must be one of {sorted(DIETS)}")
        diet = updates["diet"]
    if "allergens" in updates:
        value = updates["allergens"]
        if isinstance(value, str):
            value = value.split(",")
        if not isinstance(value, list):
            raise ShopError("allergens must be a list")
        allergens = normalise_allergens(value)
    if "budget" in updates:
        raw = updates["budget"]
        if isinstance(raw, bool):
            raise ShopError("budget must be between 1 and 100000")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ShopError("budget must be between 1 and 100000") from None
        if not value.is_integer() or not 0 < value <= 100000:
            raise ShopError("budget must be between 1 and 100000")
        budget = int(value)
    updated = {**user, "diet": diet, "allergens": json.dumps(allergens), "budget": budget}
    removed = []
    with db.lock:
        db.run("UPDATE users SET diet=?, allergens=?, budget=? WHERE id=?",
               diet, json.dumps(allergens), budget, user_id)
        db.run("DELETE FROM confirmations WHERE user_id=?", user_id)
        for item in view_cart(user_id)["items"]:
            dish = db.one(DISH_SQL + " WHERE d.id=?", item["dish_id"])
            if dish is not None and _blocked(updated, dish):
                db.run("DELETE FROM cart WHERE user_id=? AND dish_id=?", user_id, item["dish_id"])
                removed.append(item["name"])
    return {"user_id": user_id, "email": user["email"], "diet": diet, "allergens": allergens,
            "budget": budget, "city": user["city"], "address": user["address"],
            "removed_from_cart": removed}


# ---------- group orders ----------
GROUP_ITEM_SQL = """SELECT gi.user_id member_id, gi.quantity group_quantity, u.email added_by,
  d.*, r.name restaurant, r.city, r.cuisine, r.lat, r.lng, r.open_hours, r.is_open,
  r.rating restaurant_rating
  FROM group_items gi JOIN dishes d ON d.id=gi.dish_id
  JOIN restaurants r ON r.id=d.restaurant_id JOIN users u ON u.id=gi.user_id"""


def list_restaurants(user_id: int) -> list[dict]:
    """Open restaurants in the user's city, with how many dishes fit their profile."""
    user = _user(user_id)
    rows = db.all_rows("SELECT id, name, cuisine, rating, city, is_open, open_hours, image "
                       "FROM restaurants WHERE city=? ORDER BY rating DESC", user["city"])
    counts: dict[str, int] = {}
    min_prices: dict[str, int] = {}
    etas: dict[str, int] = {}
    for dish in db.all_rows(DISH_SQL + " WHERE r.city=?", user["city"]):
        if _blocked(user, dish):
            continue
        rid = dish["restaurant_id"]
        counts[rid] = counts.get(rid, 0) + 1
        min_prices[rid] = min(min_prices.get(rid, dish["price"]), dish["price"])
        eta = eta_minutes(dish["prep_minutes"], dish["lat"], dish["lng"], user["lat"], user["lng"])
        etas[rid] = min(etas.get(rid, eta), eta)
    return [{"restaurant_id": r["id"], "name": r["name"], "cuisine": r["cuisine"],
             "rating": r["rating"], "city": r["city"],
             "image": restaurant_image(r["cuisine"], r["image"]),
             "safe_dish_count": counts.get(r["id"], 0),
             "min_price": min_prices.get(r["id"]),
             "eta_minutes": etas.get(r["id"])}
            for r in rows if is_open(r["is_open"], r["open_hours"])]


def _group_row(group_id: str):
    group = db.one("SELECT * FROM group_orders WHERE id=?", group_id)
    if group is None:
        raise ShopError("group order not found")
    return group


def _group_members(group_id: str) -> list:
    return db.all_rows("SELECT u.id user_id, u.email, u.diet, u.allergens, u.city, u.budget "
                       "FROM group_members m JOIN users u ON u.id=m.user_id "
                       "WHERE m.group_id=? ORDER BY m.joined_at, u.id", group_id)


def _group_items(group_id: str) -> list:
    return db.all_rows(GROUP_ITEM_SQL + " WHERE gi.group_id=? ORDER BY d.name, gi.user_id", group_id)


def _group_issues(group_id: str) -> list[dict]:
    """Re-check every group dish against every member's current profile and restaurant status.
    Returns a list of {dish_id, name, reason}; confirmation is blocked while any issue remains."""
    members, issues, seen = _group_members(group_id), [], set()
    for item in _group_items(group_id):
        for member in members:
            reason = _blocked(member, item)
            if reason:
                key = (item["id"], member["user_id"], reason)
                if key not in seen:
                    seen.add(key)
                    who = "your profile" if member["user_id"] == item["member_id"] else member["email"]
                    issues.append({"dish_id": item["id"], "name": item["name"],
                                   "reason": f"{reason} ({who})"})
    return issues


def _group_summary(group_id: str, viewer_id: int | None = None) -> dict:
    group = _group_row(group_id)
    members = _group_members(group_id)
    items = _group_items(group_id)
    now = time.time()
    expired = group["status"] == "OPEN" and group["expires_at"] <= now
    status = "EXPIRED" if expired else group["status"]
    restaurant = db.one("SELECT name, is_open, open_hours FROM restaurants WHERE id=?",
                        group["restaurant_id"])
    closed = restaurant is None or not is_open(restaurant["is_open"], restaurant["open_hours"])
    return {
        "group_id": group["id"], "owner_id": group["owner_id"],
        "is_owner": viewer_id == group["owner_id"],
        "is_member": any(m["user_id"] == viewer_id for m in members),
        "restaurant_id": group["restaurant_id"],
        "restaurant_name": restaurant["name"] if restaurant else None,
        "restaurant_closed": closed,
        "city": group["city"], "status": status, "expired": expired,
        "expires_in_seconds": max(0, int(group["expires_at"] - now)),
        "expires_at": group["expires_at"],
        "share_path": f"/g/{group['id']}",
        "members": [{"user_id": m["user_id"], "email": m["email"]} for m in members],
        "items": [{"dish_id": i["id"], "member_id": i["member_id"], "name": i["name"],
                   "price": i["price"], "quantity": i["group_quantity"],
                   "added_by": i["added_by"], "line_total": i["price"] * i["group_quantity"]}
                  for i in items],
        "total": sum(i["price"] * i["group_quantity"] for i in items),
        "shares": [{"user_id": m["user_id"], "email": m["email"],
                    "items": sum(i["group_quantity"] for i in items if i["member_id"] == m["user_id"]),
                    "subtotal": sum(i["price"] * i["group_quantity"] for i in items
                                    if i["member_id"] == m["user_id"])}
                   for m in members],
        "issues": _group_issues(group_id) if group["status"] == "OPEN" else [],
        "order_id": group["order_id"],
    }


def create_group(user_id: int, restaurant_id: str) -> dict:
    """Owner starts an expiring group order at one open restaurant in their city."""
    user = _user(user_id)
    restaurant = db.one("SELECT * FROM restaurants WHERE id=?", restaurant_id)
    if restaurant is None:
        raise ShopError("restaurant not found")
    if restaurant["city"].lower() != user["city"].lower():
        raise ShopError(f"restaurant is not in {user['city']}")
    if not is_open(restaurant["is_open"], restaurant["open_hours"]):
        raise ShopError("the restaurant is closed")
    group_id = "grp_" + secrets.token_urlsafe(12)
    now = time.time()
    with db.lock:
        db.run("INSERT INTO group_orders(id,owner_id,restaurant_id,city,expires_at,status,order_id,"
               "created_at) VALUES(?,?,?,?,?,?,?,?)",
               group_id, user_id, restaurant_id, user["city"], now + GROUP_TTL, "OPEN", None, now)
        db.run("INSERT INTO group_members(group_id,user_id,joined_at) VALUES(?,?,?)",
               group_id, user_id, now)
    return _group_summary(group_id, user_id)


def join_group(user_id: int, group_id: str) -> dict:
    """A friend joins through the share link. Existing group dishes must be safe for them too."""
    with db.lock:
        group = _group_row(group_id)
        if group["status"] != "OPEN":
            raise ShopError("this group order is already confirmed")
        if group["expires_at"] <= time.time():
            raise ShopError("this group order link has expired")
        members = _group_members(group_id)
        if any(m["user_id"] == user_id for m in members):
            return _group_summary(group_id, user_id)
        user = _user(user_id)
        for item in _group_items(group_id):
            reason = _blocked(user, item)
            if reason:
                raise ShopError(f"cannot join: {item['name']} is {reason} for you; "
                                "ask the owner to remove it first")
        db.run("INSERT INTO group_members(group_id,user_id,joined_at) VALUES(?,?,?)",
               group_id, user_id, time.time())
    return _group_summary(group_id, user_id)


def add_group_item(group_id: str, user_id: int, dish_id: str, quantity: int = 1,
                   mode: str = "add") -> dict:
    """Add or change a member's dish. The dish must be safe for EVERY member, not just the adder."""
    if mode not in ("add", "set"):
        raise ShopError("mode must be add or set")
    with db.lock:
        group = _group_row(group_id)
        if group["status"] != "OPEN":
            raise ShopError("this group order is already confirmed")
        if group["expires_at"] <= time.time():
            raise ShopError("this group order link has expired")
        members = _group_members(group_id)
        if not any(m["user_id"] == user_id for m in members):
            raise ShopError("join the group order first")
        existing = db.one("SELECT quantity FROM group_items WHERE group_id=? AND user_id=? AND dish_id=?",
                          group_id, user_id, dish_id)
        total = quantity + (existing["quantity"] if existing and mode == "add" else 0)
        if quantity < 0 or total > 50:
            raise ShopError("quantity must be between 0 and 50")
        if total == 0:
            db.run("DELETE FROM group_items WHERE group_id=? AND user_id=? AND dish_id=?",
                   group_id, user_id, dish_id)
            return _group_summary(group_id, user_id)
        dish = db.one(DISH_SQL + " WHERE d.id=?", dish_id)
        if dish is None:
            raise ShopError("dish not found")
        if dish["restaurant_id"] != group["restaurant_id"]:
            raise ShopError("dish is not from this group's restaurant")
        for member in members:
            reason = _blocked(member, dish)
            if reason:
                who = "your profile" if member["user_id"] == user_id else member["email"]
                raise ShopError(f"cannot add {dish['name']}: {reason} ({who})")
        if existing:
            db.run("UPDATE group_items SET quantity=? WHERE group_id=? AND user_id=? AND dish_id=?",
                   total, group_id, user_id, dish_id)
        else:
            db.run("INSERT INTO group_items(group_id,user_id,dish_id,quantity) VALUES(?,?,?,?)",
                   group_id, user_id, dish_id, total)
    return _group_summary(group_id, user_id)


def remove_group_item(group_id: str, actor_id: int, dish_id: str, member_id: int | None = None) -> dict:
    """Remove a line. Members can remove their own line; the owner can remove any member's line."""
    with db.lock:
        group = _group_row(group_id)
        if group["status"] != "OPEN":
            raise ShopError("this group order is already confirmed")
        if group["expires_at"] <= time.time():
            raise ShopError("this group order link has expired")
        members = _group_members(group_id)
        if not any(m["user_id"] == actor_id for m in members):
            raise ShopError("join the group order first")
        target = actor_id if member_id is None else int(member_id)
        if target != actor_id and actor_id != group["owner_id"]:
            raise ShopError("only the owner can remove another member's dish")
        if db.one("SELECT 1 FROM group_items WHERE group_id=? AND user_id=? AND dish_id=?",
                  group_id, target, dish_id) is None:
            raise ShopError("item not found in the group order")
        db.run("DELETE FROM group_items WHERE group_id=? AND user_id=? AND dish_id=?",
               group_id, target, dish_id)
    return _group_summary(group_id, actor_id)


def group_menu(user_id: int, group_id: str) -> dict:
    """Menu of the group's restaurant, showing only dishes safe for every member."""
    group = _group_row(group_id)
    members = _group_members(group_id)
    if not any(m["user_id"] == user_id for m in members):
        raise ShopError("join the group order first")
    rows = db.all_rows(DISH_SQL + " WHERE r.id=? ORDER BY d.name", group["restaurant_id"])
    dishes = []
    for dish in rows:
        if any(_blocked(member, dish) for member in members):
            continue
        dishes.append({"dish_id": dish["id"], "name": dish["name"], "price": dish["price"],
                       "veg_type": dish["veg_type"], "spice_level": dish["spice_level"],
                       "rating": dish["rating"],
                       "image": dish_image(dish["name"], dish["veg_type"], dish["image"])})
    return {"group_id": group_id, "dishes": dishes, "hidden_for_group_safety": len(rows) - len(dishes)}


def confirm_group_order(user_id: int, group_id: str, confirm_high_value: bool = False) -> dict:
    """Only the owner may confirm. Every dish is re-checked against every member and open status."""
    with db.lock:
        group = _group_row(group_id)
        if group["owner_id"] != user_id:
            raise ShopError("only the group owner can confirm this order")
        if group["status"] != "OPEN":
            raise ShopError("this group order is already confirmed")
        if group["expires_at"] <= time.time():
            raise ShopError("this group order link has expired; start a new one")
        items = _group_items(group_id)
        if not items:
            raise ShopError("group order is empty")
        issues = _group_issues(group_id)
        if issues:
            first = issues[0]
            raise ShopError(f"cannot confirm: {first['name']} is {first['reason']}")
        total = sum(item["price"] * item["group_quantity"] for item in items)
        if total > HIGH_VALUE_LIMIT and not confirm_high_value:
            raise ShopError(f"total ₹{total} is above ₹{HIGH_VALUE_LIMIT}; confirm a second time, "
                            "then pass confirm_high_value=true")
        order_items = [{"dish_id": item["id"], "name": item["name"], "price": item["price"],
                        "quantity": item["group_quantity"], "added_by": item["added_by"]}
                       for item in items]
        order_id = db.run(
            "INSERT INTO orders(user_id,restaurant_id,items,total,created_at) VALUES(?,?,?,?,?)",
            user_id, group["restaurant_id"], json.dumps(order_items), total, time.time())
        db.run("UPDATE group_orders SET status='CONFIRMED', order_id=? WHERE id=?", order_id, group_id)
    summary = _group_summary(group_id, user_id)
    summary["order"] = track_order(user_id, order_id)
    return summary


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


def replace_cart(user_id: int, dish_id: str, quantity: int = 1) -> dict:
    """Start a fresh cart with one safe dish, replacing any other restaurant's lines.
    Used only when the user explicitly chooses to switch restaurants in the UI; the
    same diet, allergen, city and open-status checks still apply before clearing."""
    if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= 50:
        raise ShopError("quantity must be between 1 and 50")
    with db.lock:
        dish = db.one(DISH_SQL + " WHERE d.id=?", dish_id)
        if dish is None:
            raise ShopError("dish not found")
        reason = _blocked(_user(user_id), dish)
        if reason:
            raise ShopError(f"cannot add {dish['name']}: {reason}")
        db.run("DELETE FROM cart WHERE user_id=?", user_id)
        db.run("INSERT INTO cart(user_id,dish_id,quantity) VALUES(?,?,?)",
               user_id, dish_id, quantity)
        return view_cart(user_id)


def reorder_last(user_id: int) -> dict:
    """Rebuild the cart from the latest order, re-checking every rule for today's profile.
    Unsafe, closed or delisted dishes are skipped; the rest are re-added atomically."""
    order = db.one("SELECT id, items FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 1", user_id)
    if order is None:
        raise ShopError("no past orders yet")
    user, totals, skipped = _user(user_id), {}, []
    for item in json.loads(order["items"]):
        dish = db.one(DISH_SQL + " WHERE d.id=?", item["dish_id"])
        if dish is None:
            skipped.append({"name": item.get("name", item["dish_id"]), "reason": "no longer on the menu"})
            continue
        reason = _blocked(user, dish)
        if reason:
            skipped.append({"name": dish["name"], "reason": reason})
            continue
        quantity = max(1, min(int(item.get("quantity", 1)), 50))
        # A group order can hold the same dish added by two members: merge those lines.
        totals[dish["id"]] = min(50, totals.get(dish["id"], 0) + quantity)
    if not totals:
        reasons = "; ".join(f"{s['name']}: {s['reason']}" for s in skipped)
        raise ShopError(f"nothing from your last order is available now ({reasons})")
    with db.lock:
        db.run("DELETE FROM cart WHERE user_id=?", user_id)
        for dish_id, quantity in totals.items():
            db.run("INSERT INTO cart VALUES(?,?,?)", user_id, dish_id, quantity)
    return {**view_cart(user_id), "from_order": order["id"], "skipped": skipped}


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
