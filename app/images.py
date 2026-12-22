"""Representative food photos, keyed by dish name.

Every photo lives in web/images and is credited in CREDITS.md. Dishes without a
matching photo get placeholder.svg instead. The cards always label photos as
representative images, never as the actual dish from a restaurant.
"""

PLACEHOLDER = "/images/placeholder.svg"

# Keyword groups are checked in order; the first match wins.
PHOTO_RULES = [
    (("dosa",), "/images/dosa.jpg"),
    (("idli",), "/images/idli.jpg"),
    (("chole bhature",), "/images/chole_bhature.jpg"),
    (("pav bhaji",), "/images/pav_bhaji.jpg"),
    (("thali",), "/images/thali.jpg"),
    (("vada pav",), "/images/samosa.jpg"),
    (("bhel puri", "pani puri", "dabeli", "chaat"), "/images/chaat.jpg"),
    (("gulab jamun", "rasmalai", "fruit custard", "brownie", "chikki"), "/images/dessert.jpg"),
    (("paneer",), "/images/paneer.jpg"),
]

IMAGE_FILES = {
    "/images/dosa.jpg", "/images/idli.jpg", "/images/samosa.jpg",
    "/images/biryani_veg.jpg", "/images/biryani_chicken.jpg", "/images/paneer.jpg",
    "/images/chaat.jpg", "/images/dessert.jpg", "/images/thali.jpg",
    "/images/chole_bhature.jpg", "/images/pav_bhaji.jpg", PLACEHOLDER,
}


def dish_image(name: str, veg_type: str = "veg") -> str:
    """Return the local representative image path for a dish."""
    lower = str(name).lower()
    if "biryani" in lower:
        if veg_type == "veg" or "egg" in lower:
            return "/images/biryani_veg.jpg"
        return "/images/biryani_chicken.jpg"
    for keywords, path in PHOTO_RULES:
        if any(word in lower for word in keywords):
            return path
    return PLACEHOLDER
