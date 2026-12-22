"""Tests for representative food photos, credits, local image serving and card payloads."""
import json
import os
import re
from pathlib import Path

os.environ.setdefault("DB_PATH", ":memory:")

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from app import auth, db, shop
from app.images import IMAGE_FILES, PLACEHOLDER, dish_image
from app.security import HEADERS
from app.web import image_file

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "web" / "images"

db.init()


def test_every_dish_resolves_to_an_existing_local_image_or_placeholder():
    dishes = json.loads((ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))
    seen = set()
    for dish in dishes:
        path = dish_image(dish["name"], dish["veg_type"])
        assert path in IMAGE_FILES
        assert (ROOT / "web" / path.lstrip("/")).is_file(), path
        seen.add(path)
    assert PLACEHOLDER in seen, "some dishes should use the placeholder"
    assert len(seen) > 2, "several dish types should get representative photos"
    assert IMAGE_FILES == seen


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
    assert dish_image("Vada Pav", "veg") == "/images/samosa.jpg"
    assert dish_image("Aloo Paratha", "veg") == PLACEHOLDER
    assert dish_image("Something Unknown", "veg") == PLACEHOLDER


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
    user = auth.create_user({"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500})
    for meal_hour in (8, 13, 17, 20):
        result = shop.meal_suggestions(user, hour=meal_hour)
        for item in result["suggestions"]:
            assert item["image"].startswith("/images/")
            assert (ROOT / "web" / item["image"].lstrip("/")).is_file()
            for field in ("name", "restaurant", "price", "eta_minutes", "rating"):
                assert item[field] not in (None, ""), field
    for key in ("budget", "fast", "rated", "spicy"):
        result = shop.quick_filter(user, [key])
        for dish in result["dishes"]:
            assert dish["image"].startswith("/images/")
            assert (ROOT / "web" / dish["image"].lstrip("/")).is_file()
            for field in ("name", "restaurant", "price", "eta_minutes", "rating"):
                assert dish[field] not in (None, ""), field


def test_app_labels_images_as_representative_and_falls_back_to_placeholder():
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "Representative image" in script
    assert 'PLACEHOLDER_IMAGE = "/images/placeholder.svg"' in script
    assert "img.addEventListener(\"error\"" in script
    assert "food-add" in script and "food-card" in script
    assert "innerHTML =" not in script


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
    assert client.get("/images/not-a-real-file.jpg").status_code == 404
    assert client.get("/images/..%2Fapp.js").status_code == 404
    assert client.get("/images/..%5Capp.js").status_code == 404
    assert client.get("/images/app.js").status_code == 404


def test_csp_still_allows_only_local_assets():
    csp = dict(HEADERS)[b"content-security-policy"].decode()
    assert csp == "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert "http://" not in index and "https://" not in index
