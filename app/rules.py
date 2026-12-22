"""Guardrails. Pure functions, so every rule is easy to test and to explain."""
import math
import os
from datetime import datetime, timedelta, timezone

DIETS = {"veg", "jain", "eggetarian", "nonveg"}
ALLERGEN_ALIASES = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "milk": "dairy", "lactose": "dairy", "eggs": "egg", "wheat": "gluten", "soya": "soy",
    "tree nut": "tree_nut", "tree nuts": "tree_nut", "tree_nuts": "tree_nut",
    "prawn": "shellfish", "prawns": "shellfish",
}
KNOWN_ALLERGENS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
HIGH_VALUE_LIMIT = 2000
SPEED_KMPH = 20
IST = timezone(timedelta(hours=5, minutes=30))
MEAL_KEYWORDS = {
    "breakfast": ("idli", "dosa", "upma", "poha", "paratha", "vada", "pancake", "omelette"),
    "lunch": ("thali", "biryani", "rice", "curry", "roti", "paneer", "dal"),
    "snacks": ("samosa", "chaat", "pakora", "sandwich", "vada", "roll", "momos", "fries", "dessert"),
    "dinner": ("biryani", "curry", "dosa", "thali", "roti", "paneer", "kebab", "rice"),
}
MEAL_LABELS = {"breakfast": "Breakfast", "lunch": "Lunch", "snacks": "Snacks", "dinner": "Dinner"}


def meal_for_hour(hour: int) -> str:
    """Map an IST hour (0-23) to one of the four meal windows. Night owls get dinner."""
    hour = int(hour) % 24
    if 5 <= hour < 11:
        return "breakfast"
    if 11 <= hour < 16:
        return "lunch"
    if 16 <= hour < 19:
        return "snacks"
    return "dinner"


class ShopError(Exception):
    """A rule was broken. The message is safe to show to the user."""


def normalise_allergens(values: list[str]) -> list[str]:
    """Fail closed: an allergen we do not understand is rejected, never ignored."""
    result = set()
    for value in values:
        key = str(value).strip().lower()
        if key in ("nut", "nuts"):
            result |= {"peanut", "tree_nut"}
            continue
        key = ALLERGEN_ALIASES.get(key, key)
        if key not in KNOWN_ALLERGENS:
            raise ShopError(f"unknown allergen: {value}")
        result.add(key)
    return sorted(result)


def diet_allows(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    if diet == "jain":
        return veg_type == "veg" and bool(jain_friendly)
    if diet == "veg":
        return veg_type == "veg"
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    return diet == "nonveg"


def is_open(flag: bool, hours: str, now: datetime | None = None) -> bool:
    """is_open=false always closes. Opening hours apply only if ENFORCE_HOURS=1."""
    if not flag:
        return False
    if os.getenv("ENFORCE_HOURS") != "1":
        return True
    clock = (now or datetime.now(IST)).strftime("%H:%M")
    start, end = hours.split("-")
    if start <= end:
        return start <= clock < end
    return clock >= start or clock < end  # e.g. 18:00-02:00


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle (haversine) distance in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(a))


def eta_minutes(prep: int, lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    """Prep time plus straight-line (haversine) travel at city speed."""
    return prep + math.ceil(distance_km(lat1, lng1, lat2, lng2) / SPEED_KMPH * 60)
