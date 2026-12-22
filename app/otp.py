"""Email OTP challenges for password logins.

Rules: 6-digit code, stored only as a keyed hash, expires after 5 minutes, single
use, at most 5 wrong attempts, and a 60-second wait between resends.
"""
import hashlib
import hmac
import math
import os
import re
import secrets
import time

from app import db
from app.rules import ShopError

OTP_TTL = 300
OTP_RESEND_SECONDS = 60
OTP_MAX_ATTEMPTS = 5
CODE_PATTERN = re.compile(r"^\d{6}$")

# Used only when OTP_HASH_KEY is not set. Restarting the server then invalidates
# unused codes, which is safe; production should set OTP_HASH_KEY.
_EPHEMERAL_KEY = secrets.token_bytes(32)


class OTPError(ShopError):
    """A verification rule was broken; status_code and retry_after help the API reply."""

    def __init__(self, message: str, status_code: int = 400, retry_after: int | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def _key() -> bytes:
    value = os.getenv("OTP_HASH_KEY", "").strip()
    return value.encode("utf-8") if value else _EPHEMERAL_KEY


def hash_code(challenge_id: str, email: str, code: str) -> str:
    """Keyed hash, so the database alone cannot be brute-forced for a 6-digit code."""
    message = f"{challenge_id}:{email}:{code}".encode("utf-8")
    return hmac.new(_key(), message, hashlib.sha256).hexdigest()


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    shown = local[:2] if len(local) > 2 else local[:1]
    return f"{shown}***@{domain}"


def _public(challenge_id: str, email: str, now: float, expires_at: float, resend_at: float) -> dict:
    return {
        "otp_required": True,
        "challenge_id": challenge_id,
        "email": mask_email(email),
        "expires_in_seconds": max(0, math.ceil(expires_at - now)),
        "resend_after_seconds": max(0, math.ceil(resend_at - now)),
        "attempts_allowed": OTP_MAX_ATTEMPTS,
    }


def _new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def start_challenge(user_id: int, email: str) -> tuple[dict, str, str]:
    """Create a fresh challenge and invalidate earlier unused codes for the user.
    Returns (public details for the browser, plaintext code for the mailer, email)."""
    now = time.time()
    challenge_id = "otp_" + secrets.token_urlsafe(24)
    code = _new_code()
    code_hash = hash_code(challenge_id, email, code)
    expires_at = now + OTP_TTL
    resend_at = now + OTP_RESEND_SECONDS
    with db.lock:
        db.run("DELETE FROM otp_challenges WHERE used = 1 OR expires_at < ?", now - 86400)
        db.run("UPDATE otp_challenges SET used = 1 WHERE user_id = ? AND used = 0", user_id)
        db.run("INSERT INTO otp_challenges(id, user_id, email, code_hash, created_at, expires_at, "
               "resend_at, attempts, used) VALUES(?,?,?,?,?,?,?,?,0)",
               challenge_id, user_id, email, code_hash, now, expires_at, resend_at, 0)
    return _public(challenge_id, email, now, expires_at, resend_at), code, email


def cancel_challenge(challenge_id: str) -> None:
    db.run("UPDATE otp_challenges SET used = 1 WHERE id = ?", challenge_id)


def _row(challenge_id: str):
    return db.one("SELECT * FROM otp_challenges WHERE id = ?", challenge_id)


def _active(row, now: float) -> bool:
    return row is not None and not int(row["used"]) and row["expires_at"] > now


def verify_challenge(challenge_id: str, code: str) -> int:
    """Return the user id when the code is valid. A valid code is consumed immediately."""
    code = str(code).strip()
    now = time.time()
    with db.lock:
        row = _row(challenge_id)
        if not _active(row, now):
            raise OTPError("verification code is invalid or expired", 400)
        if int(row["attempts"]) >= OTP_MAX_ATTEMPTS:
            raise OTPError("too many wrong attempts; request a new code", 429)
        expected = hash_code(challenge_id, row["email"], code) if CODE_PATTERN.fullmatch(code) else ""
        if not expected or not hmac.compare_digest(row["code_hash"], expected):
            attempts = int(row["attempts"]) + 1
            db.run("UPDATE otp_challenges SET attempts = ? WHERE id = ?", attempts, challenge_id)
            if attempts >= OTP_MAX_ATTEMPTS:
                raise OTPError("too many wrong attempts; request a new code", 429)
            left = OTP_MAX_ATTEMPTS - attempts
            raise OTPError(f"wrong code; {left} attempt{'s' if left != 1 else ''} left", 400)
        db.run("UPDATE otp_challenges SET used = 1 WHERE id = ? AND used = 0", challenge_id)
        return int(row["user_id"])


def resend_challenge(challenge_id: str) -> tuple[dict, str, str]:
    """Send a new code on the same challenge, only after the 60-second wait."""
    now = time.time()
    with db.lock:
        row = _row(challenge_id)
        if not _active(row, now):
            raise OTPError("verification request is invalid or expired; please log in again", 400)
        wait = max(0, math.ceil(row["resend_at"] - now))
        if wait > 0:
            raise OTPError(f"please wait {wait} seconds before requesting another code", 429, wait)
        email = row["email"]
        code = _new_code()
        expires_at = now + OTP_TTL
        resend_at = now + OTP_RESEND_SECONDS
        db.run("UPDATE otp_challenges SET code_hash = ?, created_at = ?, expires_at = ?, resend_at = ?, "
               "attempts = 0 WHERE id = ?",
               hash_code(challenge_id, email, code), now, expires_at, resend_at, challenge_id)
    return _public(challenge_id, email, now, expires_at, resend_at), code, email
