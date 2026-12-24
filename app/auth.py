"""Users, passwords and bearer tokens. Only hashes are stored."""
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import time

from app import db, reset_email
from app.rules import DIETS, ShopError, normalise_allergens

TOKEN_TTL = 60 * 60 * 24 * 45

# Login-page password reset: an emailed 6-digit code when an HTTPS email provider is
# configured, otherwise verification against the city and delivery address saved at signup.
RESET_TTL = 300
RESET_RESEND_SECONDS = 60
RESET_MAX_ATTEMPTS = 5
RESET_MAX_FAILURES = 5
RESET_LOCK_SECONDS = 15 * 60
CODE_PATTERN = re.compile(r"^\d{6}$")

# Used only when RESET_CODE_KEY is unset. Restarting the server then invalidates
# unused reset codes, which is safe; production may set RESET_CODE_KEY.
_EPHEMERAL_RESET_KEY = secrets.token_bytes(32)


class ResetError(ShopError):
    """A password reset rule was broken; status_code and retry_after help the API reply."""

    def __init__(self, message: str, status_code: int = 400, retry_after: int | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def _hash_password(password: str, salt: bytes) -> str:
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return salt.hex() + "$" + digest.hex()


def _check_password(password, stored) -> bool:
    if not isinstance(password, str) or not stored or "$" not in stored:
        return False
    try:
        salt = bytes.fromhex(stored.split("$")[0])
    except ValueError:
        return False
    return secrets.compare_digest(_hash_password(password, salt), stored)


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


def login(email: str, password: str) -> str:
    """Check email + password and return a fresh bearer token."""
    row = db.one("SELECT id, password FROM users WHERE email=?", email)
    if row and _check_password(password, row["password"]):
        return issue_token(row["id"])
    raise ShopError("wrong email or password")


# ---------- password reset (login page, no pre-set recovery question) ----------
def _reset_key() -> bytes:
    value = os.getenv("RESET_CODE_KEY", "").strip()
    return value.encode("utf-8") if value else _EPHEMERAL_RESET_KEY


def hash_reset_code(challenge_id: str, email: str, code: str) -> str:
    """Keyed hash so the database alone cannot be brute-forced for a 6-digit code."""
    message = f"reset:{challenge_id}:{email}:{code}".encode("utf-8")
    return hmac.new(_reset_key(), message, hashlib.sha256).hexdigest()


def _new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    shown = local[:2] if len(local) > 2 else local[:1]
    return f"{shown}***@{domain}"


def _normalise_address(value) -> str:
    if not isinstance(value, str):
        return ""
    text = "".join(ch if ch.isalnum() else " " for ch in value.lower())
    return " ".join(text.split())


def _normalise_city(value) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.strip().lower().split())


def _validate_new_password(new_password) -> None:
    if not isinstance(new_password, str) or len(new_password) < 8:
        raise ShopError("new password must be at least 8 characters")


def _account_details_method() -> dict:
    return {
        "method": "account_details",
        "message": "Enter the city and delivery address saved on your account to verify it's you.",
    }


def start_reset(email: str) -> dict:
    """Begin password recovery from the login page.
    Sends a 6-digit code to the registered email when an email provider is configured and
    the account exists; otherwise falls back to verifying the saved city and delivery address."""
    user = db.one("SELECT id, email FROM users WHERE email=?", email)
    if user is None or not reset_email.is_configured():
        return _account_details_method()
    now = time.time()
    challenge_id = "pr_" + secrets.token_urlsafe(24)
    code = _new_code()
    expires_at = now + RESET_TTL
    resend_at = now + RESET_RESEND_SECONDS
    with db.lock:
        db.run("DELETE FROM password_reset WHERE used = 1 OR expires_at < ?", now - 86400)
        db.run("INSERT INTO password_reset(id, user_id, email, code_hash, created_at, expires_at, "
               "resend_at, attempts, used) VALUES(?,?,?,?,?,?,?,0,0)",
               challenge_id, user["id"], user["email"],
               hash_reset_code(challenge_id, user["email"], code), now, expires_at, resend_at)
    try:
        reset_email.send_reset_code(user["email"], code)
    except reset_email.EmailError:
        db.run("UPDATE password_reset SET used = 1 WHERE id = ?", challenge_id)
        return _account_details_method()
    with db.lock:
        db.run("UPDATE password_reset SET used = 1 WHERE user_id = ? AND used = 0 AND id != ?",
               user["id"], challenge_id)
    return {
        "method": "email_otp",
        "challenge_id": challenge_id,
        "email": _mask_email(user["email"]),
        "expires_in_seconds": RESET_TTL,
        "resend_after_seconds": RESET_RESEND_SECONDS,
        "message": "We emailed a 6-digit reset code to your registered email.",
    }


def resend_reset(challenge_id: str) -> dict:
    """Send a fresh code on the same reset challenge, after the 60-second wait."""
    if not reset_email.is_configured():
        raise ResetError("reset email is not configured", 400)
    now = time.time()
    row = db.one("SELECT * FROM password_reset WHERE id = ?", challenge_id)
    if row is None or int(row["used"]) or float(row["expires_at"]) <= now:
        raise ResetError("reset request is invalid or expired; start again", 400)
    wait = max(0, math.ceil(float(row["resend_at"]) - now))
    if wait > 0:
        raise ResetError(f"please wait {wait} seconds before requesting another code", 429, wait)
    code = _new_code()
    expires_at = now + RESET_TTL
    resend_at = now + RESET_RESEND_SECONDS
    try:
        reset_email.send_reset_code(row["email"], code)
    except reset_email.EmailError as error:
        raise ResetError(str(error), 503) from None
    with db.lock:
        db.run("UPDATE password_reset SET code_hash = ?, created_at = ?, expires_at = ?, "
               "resend_at = ?, attempts = 0 WHERE id = ?",
               hash_reset_code(challenge_id, row["email"], code), now, expires_at, resend_at,
               challenge_id)
    return {"ok": True, "expires_in_seconds": RESET_TTL,
            "resend_after_seconds": RESET_RESEND_SECONDS}


def reset_with_otp(challenge_id, code, new_password) -> dict:
    """Verify an emailed reset code and set a new password. Invalidates every session."""
    _validate_new_password(new_password)
    if not isinstance(challenge_id, str) or not challenge_id:
        raise ShopError("reset request is invalid or expired; start again")
    code_text = str(code).strip() if code is not None else ""
    now = time.time()
    with db.lock:
        row = db.one("SELECT * FROM password_reset WHERE id = ?", challenge_id)
        if row is None or int(row["used"]) or float(row["expires_at"]) <= now:
            raise ShopError("reset code is invalid or expired; request a new code")
        attempts = int(row["attempts"] or 0)
        if attempts >= RESET_MAX_ATTEMPTS:
            raise ResetError("too many wrong attempts; request a new code", 429)
        expected = (hash_reset_code(challenge_id, row["email"], code_text)
                    if CODE_PATTERN.fullmatch(code_text) else "")
        if not expected or not hmac.compare_digest(row["code_hash"], expected):
            attempts += 1
            db.run("UPDATE password_reset SET attempts = ? WHERE id = ?", attempts, challenge_id)
            if attempts >= RESET_MAX_ATTEMPTS:
                raise ResetError("too many wrong attempts; request a new code", 429)
            left = RESET_MAX_ATTEMPTS - attempts
            raise ShopError(f"wrong code; {left} attempt{'s' if left != 1 else ''} left")
        user_id = int(row["user_id"])
        db.run("UPDATE users SET password = ? WHERE id = ?",
               _hash_password(new_password, secrets.token_bytes(16)), user_id)
        db.run("UPDATE password_reset SET used = 1 WHERE user_id = ? AND used = 0", user_id)
        db.run("DELETE FROM password_reset_guard WHERE user_id = ?", user_id)
        db.run("DELETE FROM tokens WHERE user_id = ?", user_id)
    return {"ok": True}


def reset_with_address(email: str, address, new_password, city=None) -> dict:
    """Verify the city and delivery address saved at signup and set a new password.
    Works for every existing account without any recovery setup. Five wrong attempts
    lock reset for 15 minutes; a successful reset signs out every existing session."""
    _validate_new_password(new_password)
    user = db.one("SELECT id, address, city FROM users WHERE email = ?", email)
    supplied = _normalise_address(address)
    supplied_city = _normalise_city(city)
    if user is None or len(supplied) < 3 or len(supplied) > 200 or not supplied_city:
        raise ShopError("could not verify that email, city and delivery address")
    stored = _normalise_address(user["address"])
    stored_city = _normalise_city(user["city"])
    now = time.time()
    with db.lock:
        guard = db.one("SELECT failures, locked_until FROM password_reset_guard WHERE user_id = ?",
                       user["id"])
        if guard is not None and guard["locked_until"] and float(guard["locked_until"]) > now:
            wait = max(1, math.ceil(float(guard["locked_until"]) - now))
            raise ResetError(f"too many wrong attempts; try again in {wait} seconds", 429, wait)
        city_ok = bool(stored_city) and hmac.compare_digest(
            stored_city.encode("utf-8"), supplied_city.encode("utf-8"))
        address_ok = bool(stored) and hmac.compare_digest(
            stored.encode("utf-8"), supplied.encode("utf-8"))
        ok = city_ok and address_ok
        if not ok:
            failures = (int(guard["failures"] or 0) + 1) if guard is not None else 1
            locked_until = now + RESET_LOCK_SECONDS if failures >= RESET_MAX_FAILURES else 0
            if guard is None:
                db.run("INSERT INTO password_reset_guard(user_id, failures, locked_until) "
                       "VALUES(?,?,?)", user["id"], failures, locked_until)
            else:
                db.run("UPDATE password_reset_guard SET failures = ?, locked_until = ? "
                       "WHERE user_id = ?", failures, locked_until, user["id"])
            if locked_until:
                raise ResetError("too many wrong attempts; try again in 15 minutes", 429,
                                 RESET_LOCK_SECONDS)
            raise ShopError("could not verify that email, city and delivery address")
        db.run("UPDATE users SET password = ? WHERE id = ?",
               _hash_password(new_password, secrets.token_bytes(16)), user["id"])
        db.run("DELETE FROM password_reset_guard WHERE user_id = ?", user["id"])
        db.run("UPDATE password_reset SET used = 1 WHERE user_id = ? AND used = 0", user["id"])
        db.run("DELETE FROM tokens WHERE user_id = ?", user["id"])
    return {"ok": True}
