"""Users, passwords and bearer tokens. Only hashes are stored."""
import hashlib
import json
import secrets
import time

from app import db
from app.rules import DIETS, ShopError, normalise_allergens

TOKEN_TTL = 60 * 60 * 24 * 45

# Fixed recovery questions for password reset without OTP or email.
QUESTIONS = {
    "pet": "What was the name of your first pet?",
    "birth_city": "In which city were you born?",
    "childhood_nickname": "What was your childhood nickname?",
    "first_car": "What was the model of your first car?",
    "favourite_food": "What is your favourite food?",
}
RESET_MAX_FAILURES = 5
RESET_LOCK_SECONDS = 15 * 60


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


def _normalise_answer(answer) -> str:
    if not isinstance(answer, str):
        raise ShopError("answer must be text")
    text = " ".join(answer.strip().lower().split())
    if len(text) < 2:
        raise ShopError("recovery answer must be at least 2 characters")
    if len(text) > 200:
        raise ShopError("recovery answer is too long")
    return text


def validate_recovery(question, answer) -> tuple[str, str]:
    key = str(question).strip().lower() if question is not None else ""
    if key not in QUESTIONS:
        raise ShopError("choose a valid recovery question")
    return key, _normalise_answer(answer)


def set_recovery(user_id: int, question, answer) -> dict:
    """Store (or replace) the user's recovery question. The answer is stored only as a salted hash."""
    key, normalised = validate_recovery(question, answer)
    stored = _hash_password(normalised, secrets.token_bytes(16))
    with db.lock:
        if db.one("SELECT 1 FROM password_recovery WHERE user_id=?", user_id):
            db.run("UPDATE password_recovery SET question=?, answer_hash=?, failures=0, locked_until=0 "
                   "WHERE user_id=?", key, stored, user_id)
        else:
            db.run("INSERT INTO password_recovery(user_id,question,answer_hash,failures,locked_until) "
                   "VALUES(?,?,?,0,0)", user_id, key, stored)
    return {"ok": True, "question": key, "question_text": QUESTIONS[key]}


def update_recovery(user_id: int, password, question, answer) -> dict:
    """Set or change the recovery question from a logged-in session; requires the current password."""
    row = db.one("SELECT password FROM users WHERE id=?", user_id)
    if row is None or not _check_password(password, row["password"]):
        raise ShopError("current password is incorrect")
    return set_recovery(user_id, question, answer)


def has_recovery(user_id: int) -> bool:
    return db.one("SELECT 1 FROM password_recovery WHERE user_id=?", user_id) is not None


def recovery_question(email: str) -> dict:
    user = db.one("SELECT id FROM users WHERE email=?", email)
    if user is None:
        raise ShopError("account not found")
    rec = db.one("SELECT question FROM password_recovery WHERE user_id=?", user["id"])
    if rec is None:
        raise ShopError("no recovery question is set for this account. Log in and set one under "
                        "Password recovery, then try again.")
    question = rec["question"]
    return {"question": question, "question_text": QUESTIONS.get(question, question)}


def reset_password(email: str, answer, new_password) -> dict:
    """Reset a password after verifying the hashed recovery answer. No OTP or email is used.
    Five wrong answers lock recovery for 15 minutes; a successful reset signs out all sessions."""
    if not isinstance(new_password, str) or len(new_password) < 8:
        raise ShopError("new password must be at least 8 characters")
    user = db.one("SELECT id FROM users WHERE email=?", email)
    if user is None:
        raise ShopError("password reset is not available for this account")
    rec = db.one("SELECT answer_hash, failures, locked_until FROM password_recovery WHERE user_id=?",
                 user["id"])
    if rec is None:
        raise ShopError("password reset is not available for this account")
    now = time.time()
    if rec["locked_until"] and rec["locked_until"] > now:
        raise ShopError("too many wrong answers. Try again later.")
    try:
        normalised = _normalise_answer(answer)
    except ShopError:
        normalised = ""
    if not normalised or not _check_password(normalised, rec["answer_hash"]):
        failures = int(rec["failures"] or 0) + 1
        locked_until = now + RESET_LOCK_SECONDS if failures >= RESET_MAX_FAILURES else 0
        db.run("UPDATE password_recovery SET failures=?, locked_until=? WHERE user_id=?",
               failures, locked_until, user["id"])
        raise ShopError("incorrect answer")
    with db.lock:
        db.run("UPDATE users SET password=? WHERE id=?",
               _hash_password(new_password, secrets.token_bytes(16)), user["id"])
        db.run("UPDATE password_recovery SET failures=0, locked_until=0 WHERE user_id=?", user["id"])
        db.run("DELETE FROM tokens WHERE user_id=?", user["id"])
    return {"ok": True}
