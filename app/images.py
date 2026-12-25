"""Representative food photos for dishes and restaurant cuisines.

Every photo lives in web/images and is credited in CREDITS.md. The dataset files
(data/dishes.json and data/restaurants.json) carry an explicit local ``image`` path
for every record; the name/cuisine maps here are the fallback for ad-hoc names
(for example chat text or older tool payloads). Unknown names get placeholder.svg.
The cards always label photos as representative images, never as the actual dish
from a restaurant.
"""
from pathlib import Path

PLACEHOLDER = "/images/placeholder.svg"
IMAGE_DIR = Path(__file__).resolve().parent.parent / "web" / "images"

# Food photos are flat local filenames so the CSP and the image route stay simple.
IMAGE_FILES = {
    f"/images/{path.name}"
    for path in IMAGE_DIR.iterdir()
    if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".svg"}
}
IMAGE_FILES.add(PLACEHOLDER)

# Base dish name (without the optional " (variant)" suffix) -> local photo.
DISH_IMAGES = {
    "aloo paratha": "/images/dish_aloo_paratha.jpg",
    "bhel puri": "/images/dish_bhel_puri.jpg",
    "butter chicken": "/images/dish_butter_chicken.jpg",
    "chettinad chicken": "/images/dish_chettinad_chicken.jpg",
    "chicken burger": "/images/dish_chicken_burger.jpg",
    "chicken kathi roll": "/images/dish_chicken_kathi_roll.jpg",
    "cheese burger": "/images/dish_veg_burger_2.jpg",
    "aloo tikki burger": "/images/dish_veg_burger_3.jpg",
    "chilli paneer": "/images/dish_chilli_paneer.jpg",
    "chocolate brownie": "/images/dish_chocolate_brownie.jpg",
    "chole bhature": "/images/chole_bhature.jpg",
    "crab masala": "/images/dish_crab_masala.jpg",
    "dabeli": "/images/dish_dabeli.jpg",
    "dal makhani": "/images/dish_dal_makhani.jpg",
    "egg biryani": "/images/dish_egg_biryani.jpg",
    "egg fried rice": "/images/dish_egg_fried_rice.jpg",
    "fish fry": "/images/dish_fish_fry.jpg",
    "fruit custard": "/images/dish_fruit_custard.jpg",
    "grilled chicken bowl": "/images/dish_grilled_chicken_bowl.jpg",
    "gulab jamun": "/images/dessert.jpg",
    "hyderabadi chicken biryani": "/images/biryani_chicken.jpg",
    "idli sambar": "/images/idli.jpg",
    "jeera rice": "/images/dish_jeera_rice.jpg",
    "kadai paneer": "/images/dish_kadai_paneer.jpg",
    "kung pao chicken": "/images/dish_kung_pao_chicken.jpg",
    "lemon rice": "/images/dish_lemon_rice.jpg",
    "masala dosa": "/images/dosa.jpg",
    "medu vada": "/images/dish_medu_vada.jpg",
    "millet khichdi": "/images/dish_millet_khichdi.jpg",
    "mutton biryani": "/images/dish_mutton_biryani.jpg",
    "mysore masala dosa": "/images/dish_mysore_masala_dosa.jpg",
    "paneer biryani": "/images/dish_paneer_biryani.jpg",
    "paneer butter masala": "/images/paneer.jpg",
    "paneer tikka salad": "/images/dish_paneer_tikka_salad.jpg",
    "pani puri": "/images/dish_pani_puri.jpg",
    "pav bhaji": "/images/pav_bhaji.jpg",
    "peanut chikki": "/images/dish_peanut_chikki.jpg",
    "prawn curry": "/images/dish_prawn_curry.jpg",
    "quinoa salad": "/images/dish_quinoa_salad.jpg",
    "rasmalai": "/images/dish_rasmalai.jpg",
    "rava upma": "/images/dish_rava_upma.jpg",
    "rogan josh": "/images/dish_rogan_josh.jpg",
    "schezwan fried rice": "/images/dish_schezwan_fried_rice.jpg",
    "sprouts chaat": "/images/chaat.jpg",
    "vada pav": "/images/dish_vada_pav.jpg",
    "veg burger": "/images/dish_veg_burger.jpg",
    "veg dum biryani": "/images/biryani_veg.jpg",
    "veg hakka noodles": "/images/dish_veg_hakka_noodles.jpg",
    "veg manchurian": "/images/dish_veg_manchurian.jpg",
    "veg thali": "/images/thali.jpg",
}

# Cuisine -> local cover photo for restaurants (representative of the cuisine).
CUISINE_IMAGES = {
    "south indian": "/images/restaurant_south_indian.jpg",
    "chinese": "/images/restaurant_chinese.jpg",
    "street food": "/images/restaurant_street_food.jpg",
    "healthy": "/images/restaurant_healthy.jpg",
    "north indian": "/images/restaurant_north_indian.jpg",
    "seafood": "/images/restaurant_seafood.jpg",
    "biryani": "/images/restaurant_biryani.jpg",
    "desserts": "/images/restaurant_desserts.jpg",
}

# Keyword groups checked in order; the first match wins. Used for names that are not
# an exact dataset dish name (singular/plural variants, old cached payloads, etc.).
PHOTO_RULES = [
    (("dosa",), "/images/dosa.jpg"),
    (("idli",), "/images/idli.jpg"),
    (("chole bhature",), "/images/chole_bhature.jpg"),
    (("pav bhaji",), "/images/pav_bhaji.jpg"),
    (("thali",), "/images/thali.jpg"),
    (("vada pav",), "/images/dish_vada_pav.jpg"),
    (("bhel puri",), "/images/dish_bhel_puri.jpg"),
    (("pani puri",), "/images/dish_pani_puri.jpg"),
    (("dabeli",), "/images/dish_dabeli.jpg"),
    (("chaat",), "/images/chaat.jpg"),
    (("gulab jamun",), "/images/dessert.jpg"),
    (("rasmalai",), "/images/dish_rasmalai.jpg"),
    (("fruit custard",), "/images/dish_fruit_custard.jpg"),
    (("brownie",), "/images/dish_chocolate_brownie.jpg"),
    (("chikki",), "/images/dish_peanut_chikki.jpg"),
    (("chilli paneer",), "/images/dish_chilli_paneer.jpg"),
    (("kadai paneer",), "/images/dish_kadai_paneer.jpg"),
    (("paneer",), "/images/paneer.jpg"),
]


def _valid(image) -> bool:
    return isinstance(image, str) and image in IMAGE_FILES


def dish_image(name: str, veg_type: str = "veg", image: str | None = None) -> str:
    """Return the local representative image path for a dish.

    An explicit dataset ``image`` path wins when it is one of the known local files.
    Otherwise the dish base name, biryani type and keyword rules are checked in order.
    """
    if _valid(image):
        return image
    lower = str(name).strip().lower()
    base = lower.split(" (")[0].strip()
    if base in DISH_IMAGES and _valid(DISH_IMAGES[base]):
        return DISH_IMAGES[base]
    if "biryani" in lower:
        if veg_type == "veg" or "egg" in lower:
            return "/images/biryani_veg.jpg"
        return "/images/biryani_chicken.jpg"
    if "burger" in lower:
        if veg_type in ("nonveg", "egg"):
            return "/images/dish_chicken_burger.jpg"
        return "/images/dish_veg_burger.jpg"
    for keywords, path in PHOTO_RULES:
        if any(word in lower for word in keywords) and _valid(path):
            return path
    return PLACEHOLDER


def restaurant_image(cuisine: str, image: str | None = None) -> str:
    """Return the local representative cover photo for a restaurant cuisine."""
    if _valid(image):
        return image
    key = str(cuisine).strip().lower()
    path = CUISINE_IMAGES.get(key)
    return path if _valid(path) else PLACEHOLDER
