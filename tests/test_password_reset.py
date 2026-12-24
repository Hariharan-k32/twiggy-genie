"""Tests for login-page password reset: emailed 6-digit OTP when configured,
saved delivery-address fallback otherwise, lockouts, session invalidation,
and the bottom app-tab / slide-up sheet UI."""
import os
import time
from pathlib import Path

os.environ.setdefault("DB_PATH", ":memory:")

from starlette.testclient import TestClient

from app import auth, db, reset_email, server

ROOT = Path(__file__).resolve().parent.parent
db.init()
client = TestClient(server.app)
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
_seq = iter(range(1, 2000))
_EMAIL_PROVIDER_ENV = ("RESET_HOOK_URL", "RESET_HOOK_TOKEN", "RESEND_API_KEY", "BREVO_API_KEY",
                       "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM",
                       "RESET_CODE_KEY")


def headers():
    n = next(_seq)
    return {"X-Forwarded-For": f"10.77.{n // 250}.{n % 250 + 1}"}


def unique_email(tag="rp"):
    return f"{tag}{next(_seq)}@example.com"


def signup(email, password="correct-horse-1", address="3 Test Lane", **extra):
    body = {"email": email, "password": password, **PROFILE, "address": address, **extra}
    return client.post("/api/signup", headers=headers(), json=body)


def login(email, password):
    return client.post("/api/login", headers=headers(), json={"email": email, "password": password})


def forgot_start(email):
    return client.post("/api/forgot/start", headers=headers(), json={"email": email})


def forgot_resend(challenge_id):
    return client.post("/api/forgot/resend", headers=headers(), json={"challenge_id": challenge_id})


def forgot_reset(body):
    return client.post("/api/forgot/reset", headers=headers(), json=body)


def clear_email_env(monkeypatch):
    for name in _EMAIL_PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)


def fake_email(monkeypatch):
    sent = []
    monkeypatch.setattr(auth.reset_email, "is_configured", lambda: True)
    monkeypatch.setattr(auth.reset_email, "send_reset_code", lambda to, code: sent.append((to, code)))
    return sent


def me(token):
    return client.get("/api/me", headers={"Authorization": f"Bearer {token}"})


# ---------- signup + removed recovery-question endpoints ----------
def test_signup_is_password_only_and_old_recovery_routes_are_gone():
    email = unique_email()
    created = signup(email, security_question="pet", security_answer="Fluffy")
    assert created.status_code == 200, created.text
    assert set(created.json()) == {"token"}
    profile = me(created.json()["token"]).json()
    assert "has_recovery_question" not in profile
    assert profile["email"] == email

    for path in ("/api/forgot/question", "/api/security/question"):
        assert client.post(path, headers=headers(), json={"email": email}).status_code in (404, 405), path


# ---------- address-verification fallback (no email provider configured) ----------
def test_start_reset_falls_back_to_address_without_leaking_accounts(monkeypatch):
    clear_email_env(monkeypatch)
    email = unique_email()
    assert signup(email, address="Flat 4, Lake View Road").status_code == 200

    known = forgot_start(email.upper())
    assert known.status_code == 200, known.text
    assert known.json()["method"] == "account_details"
    assert "delivery address" in known.json()["message"].lower()
    assert "city" in known.json()["message"].lower()
    assert "challenge_id" not in known.json()

    # Unknown emails get the same response (no account enumeration).
    unknown = forgot_start(unique_email("ghost"))
    assert unknown.status_code == 200
    assert unknown.json() == known.json()

    for bad in ("", "not-an-email", "a@", 123):
        assert forgot_start(bad).status_code == 400, bad
    assert client.post("/api/forgot/start", headers=headers(), content="[]").status_code == 400


def test_address_reset_normalises_address_signs_out_sessions_and_validates(monkeypatch):
    clear_email_env(monkeypatch)
    email = unique_email()
    first = signup(email, address="Flat 4, Lake View Road").json()["token"]
    second = login(email, "correct-horse-1").json()["token"]

    for body in (
        {"email": email, "city": "Bengaluru", "address": "Flat 4, Lake View Road", "new_password": "short"},
        {"email": email, "city": "Bengaluru", "address": "", "new_password": "brand-new-pass-2"},
        {"email": email, "city": "Bengaluru", "address": "Flat 4, Lake View Road"},
        {"email": email, "address": "Flat 4, Lake View Road", "new_password": "brand-new-pass-2"},
        {"email": email, "city": "", "address": "Flat 4, Lake View Road", "new_password": "brand-new-pass-2"},
    ):
        response = forgot_reset(body)
        assert response.status_code == 400, body

    # Wrong address or wrong city gets a generic error and does not sign sessions out.
    for wrong in (
        {"city": "Bengaluru", "address": "Flat 5, Lake View Road"},
        {"city": "Bengaluru", "address": "Somewhere else"},
        {"city": "Mumbai", "address": "Flat 4, Lake View Road"},
    ):
        response = forgot_reset({"email": email, **wrong, "new_password": "brand-new-pass-2"})
        assert response.status_code == 400
        assert "could not verify" in response.json()["error"].lower()
    assert me(second).status_code == 200

    # Punctuation, spacing and city case are normalised before comparing.
    reset = forgot_reset({"email": email.upper(),
                          "city": "  bengaluru ",
                          "address": "  flat 4   LAKE view-road ",
                          "new_password": "brand-new-pass-2"})
    assert reset.status_code == 200 and reset.json() == {"ok": True}
    for old in (first, second):
        assert me(old).status_code == 401
    assert login(email, "correct-horse-1").status_code == 400
    fresh = login(email, "brand-new-pass-2")
    assert fresh.status_code == 200 and me(fresh.json()["token"]).status_code == 200

    # Unknown accounts cannot be reset either.
    unknown = forgot_reset({"email": unique_email("nobody"), "city": "Bengaluru",
                            "address": "3 Test Lane", "new_password": "brand-new-pass-2"})
    assert unknown.status_code == 400 and "could not verify" in unknown.json()["error"].lower()


def test_address_reset_locks_after_five_wrong_attempts_until_lock_expires(monkeypatch):
    clear_email_env(monkeypatch)
    email = unique_email()
    assert signup(email, address="9 MG Road").status_code == 200
    for attempt in range(auth.RESET_MAX_FAILURES):
        response = forgot_reset({"email": email, "city": "Bengaluru", "address": "wrong street",
                                 "new_password": "new-password-1"})
        assert response.status_code == (429 if attempt == auth.RESET_MAX_FAILURES - 1 else 400)

    locked = forgot_reset({"email": email, "city": "Bengaluru", "address": "9 MG Road", "new_password": "new-password-1"})
    assert locked.status_code == 429
    assert "too many" in locked.json()["error"].lower()
    assert int(locked.headers.get("retry-after", "0")) > 0
    assert login(email, "correct-horse-1").status_code == 200

    row = db.one("SELECT failures, locked_until FROM password_reset_guard g JOIN users u ON u.id=g.user_id "
                 "WHERE u.email=?", email)
    assert row["failures"] >= auth.RESET_MAX_FAILURES and row["locked_until"] > time.time()

    db.run("UPDATE password_reset_guard SET locked_until=? WHERE user_id=(SELECT id FROM users WHERE email=?)",
           time.time() - 1, email)
    ok = forgot_reset({"email": email, "city": "Bengaluru", "address": "9 MG Road", "new_password": "new-password-1"})
    assert ok.status_code == 200
    assert db.one("SELECT failures, locked_until FROM password_reset_guard g JOIN users u ON u.id=g.user_id "
                  "WHERE u.email=?", email) is None
    assert login(email, "new-password-1").status_code == 200


def test_address_reset_wrong_city_alone_counts_toward_lockout(monkeypatch):
    clear_email_env(monkeypatch)
    email = unique_email()
    assert signup(email, address="18 Residency Road").status_code == 200
    before = login(email, "correct-horse-1").json()["token"]
    for attempt in range(auth.RESET_MAX_FAILURES - 1):
        response = forgot_reset({"email": email, "city": "Mumbai", "address": "18 Residency Road",
                                 "new_password": "city-safe-pass-1"})
        assert response.status_code == 400, attempt
    locked = forgot_reset({"email": email, "city": "Mumbai", "address": "18 Residency Road",
                           "new_password": "city-safe-pass-1"})
    assert locked.status_code == 429
    assert me(before).status_code == 200
    assert login(email, "correct-horse-1").status_code == 200


# ---------- emailed 6-digit OTP path (when an HTTPS email provider is configured) ----------
def test_email_otp_reset_flow_hashes_codes_limits_attempts_and_signs_out(monkeypatch):
    sent = fake_email(monkeypatch)
    email = unique_email()
    first = signup(email).json()["token"]
    second = login(email, "correct-horse-1").json()["token"]

    started = forgot_start(email.upper())
    assert started.status_code == 200, started.text
    data = started.json()
    assert data["method"] == "email_otp"
    assert data["challenge_id"].startswith("pr_")
    assert data["email"].startswith(email[:2]) and "***@" in data["email"]
    assert data["resend_after_seconds"] == auth.RESET_RESEND_SECONDS
    assert len(sent) == 1 and sent[0][0] == email
    code = sent[0][1]
    assert len(code) == 6 and code.isdigit()

    row = db.one("SELECT code_hash, attempts, used FROM password_reset WHERE id=?", data["challenge_id"])
    assert row["code_hash"] != code and code not in row["code_hash"]
    assert len(row["code_hash"]) == 64

    challenge = data["challenge_id"]
    for _ in range(auth.RESET_MAX_ATTEMPTS - 1):
        wrong = "000000" if code != "000000" else "111111"
        response = forgot_reset({"challenge_id": challenge, "code": wrong,
                                 "new_password": "brand-new-pass-2"})
        assert response.status_code == 400 and "attempt" in response.json()["error"].lower()
    final_wrong = forgot_reset({"challenge_id": challenge, "code": "999999",
                                "new_password": "brand-new-pass-2"})
    assert final_wrong.status_code in (400, 429)
    blocked = forgot_reset({"challenge_id": challenge, "code": code,
                            "new_password": "brand-new-pass-2"})
    assert blocked.status_code == 429
    assert me(second).status_code == 200

    # Request a fresh code: the old challenge is invalidated and a new one works.
    restarted = forgot_start(email)
    assert restarted.status_code == 200
    new_challenge = restarted.json()["challenge_id"]
    assert new_challenge != challenge and len(sent) == 2
    new_code = sent[1][1]
    stale = forgot_reset({"challenge_id": challenge, "code": code,
                          "new_password": "brand-new-pass-2"})
    assert stale.status_code == 400

    bad_format = forgot_reset({"challenge_id": new_challenge, "code": "12ab",
                               "new_password": "brand-new-pass-2"})
    assert bad_format.status_code == 400
    short = forgot_reset({"challenge_id": new_challenge, "code": new_code, "new_password": "short"})
    assert short.status_code == 400

    done = forgot_reset({"challenge_id": new_challenge, "code": new_code,
                         "new_password": "brand-new-pass-2"})
    assert done.status_code == 200 and done.json() == {"ok": True}
    for old in (first, second):
        assert me(old).status_code == 401
    assert login(email, "correct-horse-1").status_code == 400
    fresh = login(email, "brand-new-pass-2")
    assert fresh.status_code == 200 and me(fresh.json()["token"]).status_code == 200

    # Codes are single-use.
    replay = forgot_reset({"challenge_id": new_challenge, "code": new_code,
                           "new_password": "another-pass-3"})
    assert replay.status_code == 400


def test_email_otp_resend_cooldown_and_expiry(monkeypatch):
    sent = fake_email(monkeypatch)
    email = unique_email()
    assert signup(email).status_code == 200
    first = forgot_start(email).json()
    challenge = first["challenge_id"]

    too_soon = forgot_resend(challenge)
    assert too_soon.status_code == 429
    assert int(too_soon.headers.get("retry-after", "0")) > 0
    assert "wait" in too_soon.json()["error"].lower()
    assert len(sent) == 1

    db.run("UPDATE password_reset SET resend_at=? WHERE id=?", time.time() - 1, challenge)
    resent = forgot_resend(challenge)
    assert resent.status_code == 200 and resent.json()["ok"] is True
    assert len(sent) == 2
    new_code = sent[1][1]

    # A wrong format during verification does not consume attempts; expired code is refused.
    db.run("UPDATE password_reset SET expires_at=? WHERE id=?", time.time() - 1, challenge)
    expired = forgot_reset({"challenge_id": challenge, "code": new_code, "new_password": "new-password-1"})
    assert expired.status_code == 400 and "expired" in expired.json()["error"].lower()
    assert forgot_resend(challenge).status_code == 400

    # Another account is untouched by expired challenges.
    other = unique_email("other")
    assert signup(other).status_code == 200
    first_other = forgot_start(other).json()["challenge_id"]
    assert forgot_reset({"challenge_id": first_other, "code": sent[-1][1],
                         "new_password": "new-password-1"}).status_code == 200


def test_email_delivery_failure_falls_back_to_address_and_unconfigured_resend_rejected(monkeypatch):
    monkeypatch.setattr(auth.reset_email, "is_configured", lambda: True)

    def fail(to, code):
        raise reset_email.EmailError("could not send the reset email; try again later")

    monkeypatch.setattr(auth.reset_email, "send_reset_code", fail)
    email = unique_email()
    assert signup(email, address="22 Park Street").status_code == 200
    started = forgot_start(email)
    assert started.status_code == 200
    assert started.json()["method"] == "account_details"
    assert db.one("SELECT COUNT(*) AS n FROM password_reset WHERE user_id=(SELECT id FROM users "
                  "WHERE email=?) AND used=0", email)["n"] == 0
    ok = forgot_reset({"email": email, "city": "Bengaluru", "address": "22 Park Street",
                       "new_password": "new-password-1"})
    assert ok.status_code == 200

    clear_email_env(monkeypatch)
    assert forgot_resend("pr_missing").status_code == 400


# ---------- UI: previous app-style sidebar menus, login-page reset flow ----------
def test_ui_has_sidebar_menu_and_login_page_reset_without_presets():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")

    chat_start = index.index('<section class="card chat-card"')
    chat_end = index.index("</section>", chat_start)
    chat_html = index[chat_start:chat_end]
    assert 'id="chat"' in chat_html and 'id="send"' in chat_html and 'id="message"' in chat_html
    assert "filter-bar" not in chat_html and 'id="filterChips"' not in chat_html
    assert 'id="suggestions"' not in chat_html and 'id="mealLabel"' not in chat_html

    # Restored app-style sidebar: collapsible details rows, one open at a time.
    for needed in ('class="sidebar"', 'id="menuCart"', 'id="menuOrders"', 'id="menuFavorites"',
                   'id="menuGroup"', 'id="menuDiscover"', 'id="menuInsights"', 'id="menuLocation"',
                   'class="side-menu"', 'class="side-menu-head"'):
        assert needed in index, needed
    for needed in ('id="cartCount"', 'id="ordersCount"', 'id="favCount"', 'id="groupBadge"',
                   'id="filterChips"', 'id="suggestions"', 'id="mealLabel"',
                   'id="cart"', 'id="orders"', 'id="favorites"', 'id="groupPanel"',
                   'id="insights"', 'id="profileForm"', 'id="useLocation"'):
        assert needed in index, needed
    for gone in ('class="app-tabs"', 'id="sheetBackdrop"', 'id="panelPicks"', 'id="panelAccount"',
                 "securityQuestion", "securityAnswer", "recoveryForm", "recoveryStatus",
                 "menuRecovery", "has_recovery_question"):
        assert gone not in index, gone

    # Login-page reset form supports both emailed code and saved city + address verification.
    for needed in ('id="forgotForm"', 'id="forgotLink"', 'id="forgotStep1"', 'id="forgotStep2"',
                   'id="fpEmail"', 'id="fpCode"', 'id="fpCity"', 'id="fpAddress"',
                   'id="fpPassword"', 'id="fpConfirm"', 'id="forgotResend"', 'id="forgotMethod"'):
        assert needed in index, needed
    for city in ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"):
        assert city in index, city
    assert "salted hash" in index
    assert "/style.css?v=" in index and "/app.js?v=" in index
    for needed in ("/api/forgot/start", "/api/forgot/resend", "/api/forgot/reset",
                   "openForgot", "bindForgot", "openSidebarMenu", "bindSidebarMenus",
                   "email_otp"):
        assert needed in script, needed
    for gone in ("/api/forgot/question", "/api/security/question", "security_question",
                 "security_answer", "has_recovery_question", "bindAppPanels", "showPanel",
                 "closePanel", "togglePanel", "renderRecovery", "bindRecovery",
                 "openRecoveryEdit", "closeRecoveryEdit"):
        assert gone not in script, gone
    assert "innerHTML =" not in script and "innerHTML=" not in script
    assert "http://" not in index and "https://" not in index
    assert ".side-menu" in css and ".side-menu-head" in css and ".sidebar" in css
    assert ".app-tabs" not in css and ".sheet-panel" not in css
    assert ".recovery-body" not in css and ".signup-recovery" not in css
    assert ".forgot-form" in css and ".forgot-resend-row" in css and "otp-" not in css.lower()

    # App shell assets are served no-store so a stale cached script can never be paired
    # with fresh HTML after a deploy.
    for path in ("/", "/app.js", "/style.css"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "no-store" in response.headers.get("cache-control", ""), path
