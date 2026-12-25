"""Tests for representative food photos, credits, local image serving and card payloads."""
import json
import os
import re
from pathlib import Path

os.environ.setdefault("DB_PATH", ":memory:")

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from app import agent, auth, db, shop
from app.images import IMAGE_FILES, PLACEHOLDER, dish_image, restaurant_image
from app.security import HEADERS
from app.web import image_file

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "web" / "images"

db.init()


def test_every_dataset_restaurant_and_dish_has_an_existing_local_image():
    restaurants = json.loads((ROOT / "data" / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))
    assert len(restaurants) == 240 and len(dishes) == 6072
    cities = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai")
    assert {city: sum(1 for r in restaurants if r["city"] == city) for city in cities} == {
        city: 40 for city in cities}
    by_restaurant = {r["id"]: r for r in restaurants}
    assert {city: sum(1 for d in dishes if by_restaurant[d["restaurant_id"]]["city"] == city)
            for city in cities} == {city: 1012 for city in cities}
    assert len({r["id"] for r in restaurants}) == 240
    assert len({d["id"] for d in dishes}) == 6072
    for restaurant in restaurants:
        path = restaurant["image"]
        assert path.startswith("/images/") and path != PLACEHOLDER
        assert path in IMAGE_FILES
        assert (ROOT / "web" / path.lstrip("/")).is_file(), path
        assert restaurant_image(restaurant["cuisine"], path) == path
        assert restaurant_image(restaurant["cuisine"]) == path
    for dish in dishes:
        path = dish["image"]
        assert path.startswith("/images/") and path != PLACEHOLDER
        assert path in IMAGE_FILES
        assert (ROOT / "web" / path.lstrip("/")).is_file(), path
        assert dish_image(dish["name"], dish["veg_type"], path) == path


def test_same_dish_shows_varied_credited_photos_across_restaurants():
    restaurants = {r["id"]: r for r in json.loads(
        (ROOT / "data" / "restaurants.json").read_text(encoding="utf-8"))}
    dishes = json.loads((ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))
    for base, expected_photos in (("vada pav", 5), ("veg burger", 3), ("chicken burger", 2)):
        records = [d for d in dishes if d["name"].split(" (")[0].strip().lower() == base]
        by_restaurant = {}
        for dish in records:
            by_restaurant.setdefault(dish["restaurant_id"], set()).add(dish["image"])
        # Each restaurant keeps one stable photo per dish, but different restaurants
        # use different credited photos instead of repeating one identical image.
        assert all(len(images) == 1 for images in by_restaurant.values()), base
        photos = {next(iter(images)) for images in by_restaurant.values()}
        assert len(photos) == expected_photos, (base, photos)
        assert photos <= IMAGE_FILES

    burgers = [d for d in dishes if d["name"] in ("Veg Burger", "Chicken Burger")]
    assert len(burgers) == 72
    assert {d["veg_type"] for d in burgers} == {"veg", "nonveg"}
    assert all(d["name"] == ("Veg Burger" if d["veg_type"] == "veg" else "Chicken Burger")
               for d in burgers)
    assert {restaurants[d["restaurant_id"]]["city"] for d in burgers} == {
        "Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai"}
    # Burgers are now searchable in every city for both veg and non-veg profiles.
    for city in ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai"):
        veg_user = auth.create_user({"diet": "veg", "allergens": ["peanut"],
                                     "city": city, "budget": 500},
                                    email=f"burger-veg-{city}@example.com")
        veg_names = {dish["name"] for group in shop.search(veg_user, query="burgers", limit=50)
                     for dish in group["dishes"]}
        assert veg_names == {"Veg Burger"}, city
        nonveg_user = auth.create_user({"diet": "nonveg", "allergens": [],
                                        "city": city, "budget": 500},
                                       email=f"burger-nonveg-{city}@example.com")
        nonveg_names = {dish["name"] for group in shop.search(nonveg_user, query="chicken burgers",
                                                              limit=50)
                        for dish in group["dishes"]}
        assert nonveg_names == {"Chicken Burger"}, city
        assert len(shop.search(nonveg_user, query="chicken burgers", limit=50)) == 6, city


def test_every_dish_resolves_to_an_existing_local_image_or_placeholder():
    dishes = json.loads((ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))
    seen = set()
    for dish in dishes:
        path = dish_image(dish["name"], dish["veg_type"], dish.get("image"))
        assert path == dish["image"]
        assert path in IMAGE_FILES
        assert (ROOT / "web" / path.lstrip("/")).is_file(), path
        seen.add(path)
    assert PLACEHOLDER not in seen, "every dataset dish now has a local photo"
    assert len(seen) >= 40, "each dish type should have its own representative photo"
    assert seen <= IMAGE_FILES
    disk = {f"/images/{p.name}" for p in IMAGES.iterdir() if p.is_file()}
    assert IMAGE_FILES == disk
    assert dish_image("Something Unknown", "veg") == PLACEHOLDER
    assert dish_image("Mystery Biryani", "veg") == "/images/biryani_veg.jpg"
    assert dish_image("Mystery Biryani", "nonveg") == "/images/biryani_chicken.jpg"


def test_image_mapping_picks_sensible_representative_photos():
    assert dish_image("Masala Dosa (Special)", "veg") == "/images/dosa.jpg"
    assert dish_image("Idli Sambar", "veg") == "/images/idli.jpg"
    assert dish_image("Veg Dum Biryani", "veg") == "/images/biryani_veg.jpg"
    assert dish_image("Hyderabadi Chicken Biryani", "nonveg") == "/images/biryani_chicken.jpg"
    assert dish_image("Paneer Butter Masala", "veg") == "/images/paneer.jpg"
    assert dish_image("Gulab Jamun", "veg") == "/images/dessert.jpg"
    assert dish_image("Veg Thali (Coastal)", "veg") == "/images/thali.jpg"
    assert dish_image("Chole Bhature", "veg") == "/images/chole_bhature.jpg"
    assert dish_image("Pav Bhaji", "veg") == "/images/pav_bhaji.jpg"
    assert dish_image("Sprouts Chaat", "veg") == "/images/chaat.jpg"
    assert dish_image("Vada Pav", "veg") == "/images/dish_vada_pav.jpg"
    assert dish_image("Veg Burger", "veg") == "/images/dish_veg_burger.jpg"
    assert dish_image("Chicken Burger", "nonveg") == "/images/dish_chicken_burger.jpg"
    assert dish_image("Cheese Burger", "veg") == "/images/dish_veg_burger_2.jpg"
    assert dish_image("Aloo Tikki Burger", "veg") == "/images/dish_veg_burger_3.jpg"
    assert dish_image("Something Burger", "veg") == "/images/dish_veg_burger.jpg"
    assert dish_image("Something Burger", "nonveg") == "/images/dish_chicken_burger.jpg"
    assert dish_image("Aloo Paratha", "veg") == "/images/dish_aloo_paratha.jpg"
    assert dish_image("Butter Chicken", "nonveg") == "/images/dish_butter_chicken.jpg"
    assert dish_image("Chilli Paneer", "veg") == "/images/dish_chilli_paneer.jpg"
    assert dish_image("Quinoa Salad", "veg") == "/images/dish_quinoa_salad.jpg"
    assert dish_image("Something Unknown", "veg") == PLACEHOLDER
    # An explicit dataset image wins when it is a known local file.
    assert dish_image("Something Unknown", "veg", "/images/dish_dabeli.jpg") == "/images/dish_dabeli.jpg"
    assert dish_image("Aloo Paratha", "veg", "/images/../app.js") == "/images/dish_aloo_paratha.jpg"
    assert restaurant_image("South Indian") == "/images/restaurant_south_indian.jpg"
    assert restaurant_image("Chinese") == "/images/restaurant_chinese.jpg"
    assert restaurant_image("Street Food") == "/images/restaurant_street_food.jpg"
    assert restaurant_image("Healthy") == "/images/restaurant_healthy.jpg"
    assert restaurant_image("North Indian") == "/images/restaurant_north_indian.jpg"
    assert restaurant_image("Seafood") == "/images/restaurant_seafood.jpg"
    assert restaurant_image("Biryani") == "/images/restaurant_biryani.jpg"
    assert restaurant_image("Desserts") == "/images/restaurant_desserts.jpg"
    assert restaurant_image("Something Unknown") == PLACEHOLDER


def test_every_photo_is_freely_licensed_and_credited():
    credits = (ROOT / "CREDITS.md").read_text(encoding="utf-8")
    files = sorted(p.name for p in IMAGES.iterdir() if p.is_file())
    assert files, "web/images should contain photos"
    for name in files:
        assert (IMAGES / name).stat().st_size > 500, name
        assert name in credits, f"{name} is missing from CREDITS.md"
    for line in credits.splitlines():
        if line.startswith("| `") and "placeholder.svg" not in line:
            assert "commons.wikimedia.org/wiki/File:" in line
            assert re.search(r"CC BY-SA \d\.\d", line), line
            assert "creativecommons.org/licenses/by-sa/" in line
    for name in files:
        if name.endswith(".jpg"):
            assert (IMAGES / name).read_bytes()[:3] == b"\xff\xd8\xff", name
    assert "Representative image" in credits


def test_food_card_payloads_include_photo_fields():
    dataset = {d["id"]: d for d in json.loads((ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))}
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500})
    for meal_hour in (8, 13, 17, 20):
        result = shop.meal_suggestions(user, hour=meal_hour)
        for item in result["suggestions"]:
            assert item["image"] == dataset[item["dish_id"]]["image"]
            assert item["image"].startswith("/images/")
            assert (ROOT / "web" / item["image"].lstrip("/")).is_file()
            for field in ("name", "restaurant", "price", "eta_minutes", "rating"):
                assert item[field] not in (None, ""), field
    for key in ("budget", "fast", "rated", "spicy"):
        result = shop.quick_filter(user, [key])
        for dish in result["dishes"]:
            assert dish["image"] == dataset[dish["dish_id"]]["image"]
            assert dish["image"].startswith("/images/")
            assert (ROOT / "web" / dish["image"].lstrip("/")).is_file()
            for field in ("name", "restaurant", "price", "eta_minutes", "rating"):
                assert dish[field] not in (None, ""), field
    favorite = shop.set_favorite(user, result["dishes"][0]["dish_id"])
    for item in favorite["favorites"]:
        assert item["image"] == dataset[item["dish_id"]]["image"]
    restaurants = {r["id"]: r for r in json.loads((ROOT / "data" / "restaurants.json").read_text(encoding="utf-8"))}
    for listed in shop.list_restaurants(user):
        assert listed["image"] == restaurants[listed["restaurant_id"]]["image"]
        assert (ROOT / "web" / listed["image"].lstrip("/")).is_file()


def test_app_labels_images_as_representative_and_falls_back_to_placeholder():
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "Representative image" in script
    assert 'PLACEHOLDER_IMAGE = "/images/placeholder.svg"' in script
    assert "img.addEventListener(\"error\"" in script
    assert "food-add" in script and "food-card" in script
    assert "innerHTML =" not in script


def test_chat_bubble_renders_tables_and_prompt_forbids_them():
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
    # If a model ignores the prompt, Markdown tables still render as real tables
    # (built with DOM nodes, no innerHTML) instead of raw pipe characters.
    assert "function appendTable(" in script and "md-table-wrap" in script
    assert "isTableSeparator(lines[index + 1])" in script
    assert "innerHTML =" not in script and "innerHTML=" not in script
    assert ".md-table-wrap" in css and ".md-table {" in css
    # And the prompt tells Genie to keep replies short and rely on the dish cards.
    assert "Never write Markdown tables" in agent.PROMPT
    assert "Do not repeat the card contents" in agent.PROMPT
    assert "search_restaurants and get_menu" in agent.PROMPT
    # No canned card-opener example for the model to copy on every search turn.
    assert "I found some safe picks for you below" not in agent.PROMPT
    assert "which one should I add to your cart" not in agent.PROMPT
    assert "Write a fresh, specific intro each turn" in agent.PROMPT
    assert "Never reuse a stock opener" in agent.PROMPT
    assert "restaurant cards instead of dish cards" in agent.PROMPT
    # Already-shown cards are filtered before they reach the model or browser.
    assert "never shows the same dish card or restaurant card twice" in agent.PROMPT
    assert '\"already_shown\": true' in agent.PROMPT
    # Restaurant-list SSE events render their own safe restaurant cards.
    assert "function renderRestaurantsMessage(" in script
    assert "function restaurantCard(" in script
    assert 'event.type === "restaurants"' in script
    assert ".restaurant-card" in css


def test_local_image_route_serves_only_known_safe_files():
    app = Starlette(routes=[Route("/images/{filename}", image_file)])
    client = TestClient(app)
    jpg = client.get("/images/dosa.jpg")
    assert jpg.status_code == 200
    assert jpg.headers["content-type"] == "image/jpeg"
    assert "max-age" in jpg.headers.get("cache-control", "")
    svg = client.get("/images/placeholder.svg")
    assert svg.status_code == 200
    assert "image/svg+xml" in svg.headers["content-type"]
    new_photo = client.get("/images/dish_aloo_paratha.jpg")
    assert new_photo.status_code == 200
    assert new_photo.headers["content-type"] == "image/jpeg"
    restaurant_cover = client.get("/images/restaurant_south_indian.jpg")
    assert restaurant_cover.status_code == 200
    assert restaurant_cover.headers["content-type"] == "image/jpeg"
    assert client.get("/images/not-a-real-file.jpg").status_code == 404
    assert client.get("/images/..%2Fapp.js").status_code == 404
    assert client.get("/images/..%5Capp.js").status_code == 404
    assert client.get("/images/app.js").status_code == 404


def test_csp_still_allows_only_local_assets():
    csp = dict(HEADERS)[b"content-security-policy"].decode()
    assert csp == "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert "http://" not in index and "https://" not in index
