"""Users, passwords and bearer tokens. Only hashes are stored."""
import hashlib
import json
import secrets
import time

from app import db
from app.rules import DIETS, ShopError, normalise_allergens

TOKEN_TTL = 60 * 60 * 24 * 45


def _hash_password(password: str, salt: bytes) -> str:
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return salt.hex() + "$" + digest.hex()


def create_user(profile: dict, email: str | None = None, password: str | None = None) -> int:
    diet = profile.get("diet", "nonveg")
    if diet not in DIETS:
        raise ShopError(f"diet must be one of {sorted(DIETS)}")
    city = str(profile.get("city", "")).strip()
    budget = int(profile.get("budget", 500))
    if not 0 < budget <= 100_000:
        raise ShopError("budget must be between 1 and 100000")
    centre = db.one("SELECT city, AVG(lat) lat, AVG(lng) lng FROM restaurants "
                    "WHERE lower(city)=lower(?) GROUP BY city", city)
    if centre is None:
        raise ShopError("city is not served")
    lat = float(profile.get("lat", centre["lat"]))
    lng = float(profile.get("lng", centre["lng"]))
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ShopError("invalid location")
    stored = _hash_password(password, secrets.token_bytes(16)) if password else None
    return db.run(
        "INSERT INTO users(email,password,diet,allergens,city,budget,address,lat,lng) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        email, stored, diet, json.dumps(normalise_allergens(profile.get("allergens", []))),
        centre["city"], budget, str(profile.get("address", ""))[:200], lat, lng)


def issue_token(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    db.run("INSERT INTO tokens VALUES(?,?,?)",
           hashlib.sha256(token.encode()).hexdigest(), user_id, time.time() + TOKEN_TTL)
    return token


def user_for_token(token: str) -> int | None:
    row = db.one("SELECT user_id FROM tokens WHERE token_hash=? AND expires_at>?",
                 hashlib.sha256(token.encode()).hexdigest(), time.time())
    return row["user_id"] if row else None


def check_password(email: str, password: str) -> int:
    """Check email + password and return the user id. Callers then start the email OTP step."""
    row = db.one("SELECT id, password FROM users WHERE email=?", email)
    if row and row["password"]:
        salt = bytes.fromhex(row["password"].split("$")[0])
        if secrets.compare_digest(_hash_password(password, salt), row["password"]):
            return int(row["id"])
    raise ShopError("wrong email or password")
