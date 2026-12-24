"""Tests for forgot-password without OTP: hashed security-question recovery, lockout,
session invalidation, and the chat/quick-filter layout separation."""
import os
import time
from pathlib import Path

os.environ.setdefault("DB_PATH", ":memory:")

from starlette.testclient import TestClient

from app import auth, db, server

ROOT = Path(__file__).resolve().parent.parent
db.init()
client = TestClient(server.app)
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
_seq = iter(range(1, 500))


def headers():
    n = next(_seq)
    return {"X-Forwarded-For": f"10.99.{n // 250}.{n % 250 + 1}"}


def unique_email(tag="rp"):
    return f"{tag}{next(_seq)}@example.com"


def signup(email, password="correct-horse-1", question="pet", answer="Fluffy", **extra):
    body = {"email": email, "password": password, **PROFILE, "address": "3 Test Lane", **extra}
    if question is not None:
        body["security_question"] = question
        body["security_answer"] = answer
    return client.post("/api/signup", headers=headers(), json=body)


def login(email, password):
    return client.post("/api/login", headers=headers(), json={"email": email, "password": password})


def forgot_question(email):
    return client.post("/api/forgot/question", headers=headers(), json={"email": email})


def forgot_reset(email, answer, new_password):
    return client.post("/api/forgot/reset", headers=headers(),
                       json={"email": email, "answer": answer, "new_password": new_password})


# ---------- signup + recovery-question status ----------
def test_signup_with_and_without_recovery_question_and_validation():
    email = unique_email()
    created = signup(email, answer="  Fluffy  ")
    assert created.status_code == 200, created.text
    token = created.json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/me", headers=h).json()
    assert me["has_recovery_question"] is True
    # The answer is stored only as a salted hash, never in plain text.
    rec = db.one("SELECT question, answer_hash FROM password_recovery r JOIN users u ON u.id=r.user_id "
                 "WHERE u.email=?", email)
    assert rec["question"] == "pet"
    assert "fluffy" not in rec["answer_hash"].lower()
    assert "$" in rec["answer_hash"]

    plain = unique_email()
    plain_created = signup(plain, question=None)
    assert plain_created.status_code == 200
    plain_me = client.get("/api/me", headers={
        "Authorization": f"Bearer {plain_created.json()['token']}"}).json()
    assert plain_me["has_recovery_question"] is False

    # Partial or invalid recovery fields reject the whole signup (no half-created account).
    for question, answer in (("pet", ""), ("pet", "x"), ("unknown_q", "Fluffy"), (None, "Fluffy")):
        email = unique_email("rpbad")
        body = {"email": email, "password": "correct-horse-1", **PROFILE}
        if question is not None:
            body["security_question"] = question
        body["security_answer"] = answer
        response = client.post("/api/signup", headers=headers(), json=body)
        assert response.status_code == 400, (question, answer, response.text)
        assert db.one("SELECT 1 FROM users WHERE email=?", email) is None


# ---------- set / change recovery question from a signed-in session ----------
def test_set_recovery_question_requires_login_and_current_password():
    email = unique_email()
    token = signup(email, question=None).json()["token"]
    h = {"Authorization": f"Bearer {token}"}

    assert client.post("/api/security/question", headers=headers(),
                       json={"password": "correct-horse-1", "question": "pet", "answer": "Rex"}
                       ).status_code == 401
    wrong_pw = client.post("/api/security/question", headers=h,
                           json={"password": "wrong-password", "question": "pet", "answer": "Rex"})
    assert wrong_pw.status_code == 400 and "current password" in wrong_pw.json()["error"]
    assert client.post("/api/security/question", headers=h,
                       json={"password": "correct-horse-1", "question": "nope", "answer": "Rex"}
                       ).status_code == 400
    assert client.post("/api/security/question", headers=h,
                       json={"password": "correct-horse-1", "question": "pet", "answer": "x"}
                       ).status_code == 400
    assert client.get("/api/me", headers=h).json()["has_recovery_question"] is False
    # Forgot flow says there is no question yet.
    missing = forgot_question(email)
    assert missing.status_code == 400 and "no recovery question" in missing.json()["error"]

    saved = client.post("/api/security/question", headers=h,
                        json={"password": "correct-horse-1", "question": "birth_city", "answer": "Madurai"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["question"] == "birth_city"
    assert "city" in saved.json()["question_text"].lower()
    assert client.get("/api/me", headers=h).json()["has_recovery_question"] is True

    # Changing question later still requires the current password and replaces the old answer.
    assert forgot_question(email).json()["question"] == "birth_city"
    changed = client.post("/api/security/question", headers=h,
                          json={"password": "correct-horse-1", "question": "first_car", "answer": "Maruti 800"})
    assert changed.status_code == 200
    asked = forgot_question(email)
    assert asked.status_code == 200 and asked.json()["question"] == "first_car"
    assert "first car" in asked.json()["question_text"].lower()
    assert forgot_reset(email, "Madurai", "new-password-1").status_code == 400
    assert forgot_reset(email, "maruti   800", "new-password-1").status_code == 200


# ---------- forgot password flow ----------
def test_forgot_question_validation_and_unknown_account():
    assert forgot_question(unique_email("nobody")).status_code == 404
    bad = client.post("/api/forgot/question", headers=headers(), json={"email": "not-an-email"})
    assert bad.status_code == 400
    assert client.post("/api/forgot/question", headers=headers(), content="[]").status_code == 400

    email = unique_email()
    signup(email, question="favourite_food", answer="Dosa")
    asked = forgot_question(email.upper())
    assert asked.status_code == 200, asked.text
    assert asked.json() == {"question": "favourite_food", "question_text": "What is your favourite food?"}


def test_reset_password_with_hashed_answer_normalises_and_signs_out_all_sessions():
    email = unique_email()
    first = signup(email, answer="My First   Pet").json()["token"]
    second_token = login(email, "correct-horse-1").json()["token"]
    assert first and second_token

    for new_password, answer in (("short", "My First Pet"), ("new-password-1", "wrong"),
                                 ("new-password-1", "")):
        response = forgot_reset(email, answer, new_password)
        assert response.status_code == 400, (new_password, answer)

    # Still logged in after failed attempts.
    assert client.get("/api/me", headers={"Authorization": f"Bearer {second_token}"}).status_code == 200

    reset = forgot_reset(email, "  my first pet  ", "brand-new-pass-2")
    assert reset.status_code == 200 and reset.json() == {"ok": True}

    # Every old session was signed out and the old password no longer works.
    for old in (first, second_token):
        assert client.get("/api/me", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    assert login(email, "correct-horse-1").status_code == 400
    fresh = login(email, "brand-new-pass-2")
    assert fresh.status_code == 200 and fresh.json()["token"]
    assert client.get("/api/me", headers={
        "Authorization": f"Bearer {fresh.json()['token']}"}).status_code == 200

    # The same recovery answer still works for a later reset (answer is not consumed).
    assert forgot_reset(email, "MY FIRST PET", "another-pass-3").status_code == 200
    assert login(email, "brand-new-pass-2").status_code == 400
    assert login(email, "another-pass-3").status_code == 200


def test_reset_locks_after_five_wrong_answers_until_lock_expires():
    email = unique_email()
    signup(email, question="childhood_nickname", answer="Chintu")
    for _ in range(auth.RESET_MAX_FAILURES):
        response = forgot_reset(email, "nope", "new-password-1")
        assert response.status_code == 400 and "incorrect answer" in response.json()["error"]

    # Even the right answer is refused while locked.
    locked = forgot_reset(email, "Chintu", "new-password-1")
    assert locked.status_code == 400 and "too many" in locked.json()["error"].lower()
    assert login(email, "correct-horse-1").status_code == 200
    rec = db.one("SELECT failures, locked_until FROM password_recovery r JOIN users u ON u.id=r.user_id "
                 "WHERE u.email=?", email)
    assert rec["failures"] >= auth.RESET_MAX_FAILURES and rec["locked_until"] > time.time()

    # After the lock window passes, the correct answer succeeds and clears the counters.
    db.run("UPDATE password_recovery SET locked_until=? WHERE user_id=(SELECT id FROM users WHERE email=?)",
           time.time() - 1, email)
    ok = forgot_reset(email, "chintu", "new-password-1")
    assert ok.status_code == 200
    rec = db.one("SELECT failures, locked_until FROM password_recovery r JOIN users u ON u.id=r.user_id "
                 "WHERE u.email=?", email)
    assert rec["failures"] == 0 and not rec["locked_until"]


# ---------- UI: forgot-password form, recovery setup card, chat/filter separation ----------
def test_ui_separates_chat_from_quick_filters_and_has_no_otp_fields():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")

    chat_start = index.index('<section class="card chat-card"')
    chat_end = index.index("</section>", chat_start)
    chat_html = index[chat_start:chat_end]
    assert 'id="chat"' in chat_html and 'id="send"' in chat_html
    assert "filter-bar" not in chat_html and 'id="filterChips"' not in chat_html
    assert 'id="suggestions"' not in chat_html and 'id="mealLabel"' not in chat_html

    sidebar_start = index.index('<aside class="sidebar"')
    sidebar_html = index[sidebar_start:]
    assert 'id="filterChips"' in sidebar_html and 'id="suggestions"' in sidebar_html
    for needed in ('id="forgotForm"', 'id="forgotLink"', 'id="fpEmail"', 'id="fpAnswer"',
                   'id="fpPassword"', 'id="forgotQuestion"', 'id="securityQuestion"',
                   'id="securityAnswer"', 'id="recoveryForm"', 'id="recoveryStatus"'):
        assert needed in index, needed
    for needed in ("/api/forgot/question", "/api/forgot/reset", "/api/security/question",
                   "openForgot", "bindForgot", "renderRecovery", "bindRecovery",
                   "has_recovery_question", "security_question", "security_answer"):
        assert needed in script, needed
    assert "innerHTML =" not in script and "innerHTML=" not in script
    assert "http://" not in index and "https://" not in index
    assert ".side-menu" in css and ".forgot-form" in css and ".recovery-body" in css
    assert "otp-" not in css.lower(), "no otp- classes"
    # Sidebar is an app-style accordion: most sections are <details> that open on click.
    assert index.count('<details class="side-menu"') >= 7
    assert index.count('name="sidebar-menu"') == index.count('<details class="side-menu"')
    assert "bindSidebarMenus" in script and "openSidebarMenu" in script
