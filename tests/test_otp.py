"""Tests for email OTP login (C8): hashing, expiry, single use, attempts, resend and no logging."""
import json
import os
import re
import smtplib
import time

os.environ.setdefault("DB_PATH", ":memory:")

import pytest
from starlette.testclient import TestClient

from app import auth, db, mailer, otp, server

db.init()
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
client = TestClient(server.app)

_seq = iter(range(1, 500))


def headers():
    # A fresh client IP per request keeps the per-minute rate limiter out of unit tests.
    n = next(_seq)
    return {"X-Forwarded-For": f"10.77.{n // 250}.{n % 250 + 1}"}


def unique_email(tag):
    return f"{tag}{next(_seq)}@example.com"


def payload(email, password="correct-horse-1"):
    return {"email": email, "password": password, **PROFILE, "address": "12 Test Street"}


def login_body(email, password="correct-horse-1"):
    return {"email": email, "password": password}


@pytest.fixture
def mailbox(monkeypatch):
    """Pretend an email provider is configured and collect (to, code) instead of sending."""
    sent = []
    monkeypatch.setattr(mailer, "is_configured", lambda: True)
    monkeypatch.setattr(mailer, "send_otp_email", lambda to, code: sent.append((to, code)))
    return sent


def test_signup_sends_hashed_code_and_issues_token_only_after_verification(mailbox, capsys):
    h = headers()
    email = unique_email("signup")
    r = client.post("/api/signup", headers=h, json=payload(email))
    assert r.status_code == 200
    data = r.json()
    assert data["otp_required"] is True and data["challenge_id"].startswith("otp_")
    assert "token" not in data
    assert email not in r.text and "***@example.com" in data["email"]
    assert data["expires_in_seconds"] == 300 and 0 < data["resend_after_seconds"] <= 60
    assert data["attempts_allowed"] == 5

    assert len(mailbox) == 1
    to, code = mailbox[0]
    assert to == email and re.fullmatch(r"\d{6}", code)
    assert code not in r.text

    user = db.one("SELECT id FROM users WHERE email=?", email)
    challenge = db.one("SELECT * FROM otp_challenges WHERE id=?", data["challenge_id"])
    assert challenge["user_id"] == user["id"]
    assert challenge["code_hash"] != code and code not in challenge["code_hash"]
    assert len(challenge["code_hash"]) == 64
    assert 295 <= challenge["expires_at"] - challenge["created_at"] <= 305
    assert 55 <= challenge["resend_at"] - challenge["created_at"] <= 65
    assert challenge["attempts"] == 0 and challenge["used"] == 0
    assert db.one("SELECT COUNT(*) c FROM tokens WHERE user_id=?", user["id"])["c"] == 0
    captured = capsys.readouterr()
    assert code not in captured.out and code not in captured.err

    wrong = "000000" if code != "000000" else "111111"
    bad = client.post("/api/otp/verify", headers=headers(),
                      json={"challenge_id": data["challenge_id"], "code": wrong})
    assert bad.status_code == 400 and "4 attempts left" in bad.json()["error"]
    assert code not in bad.text
    assert db.one("SELECT attempts FROM otp_challenges WHERE id=?",
                  data["challenge_id"])["attempts"] == 1

    ok = client.post("/api/otp/verify", headers=headers(),
                     json={"challenge_id": data["challenge_id"], "code": code})
    assert ok.status_code == 200
    token = ok.json()["token"]
    assert code not in ok.text
    me = client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["email"] == email

    again = client.post("/api/otp/verify", headers=headers(),
                        json={"challenge_id": data["challenge_id"], "code": code})
    assert again.status_code == 400 and "invalid or expired" in again.json()["error"]
    captured = capsys.readouterr()
    assert code not in captured.out and code not in captured.err


def test_webhook_provider_posts_the_code_over_https(monkeypatch):
    captured = {}

    class OkResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"ok": true}'

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode())
        return OkResponse()

    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setenv("EMAIL_WEBHOOK_URL", "https://script.google.com/macros/s/abc/exec")
    monkeypatch.setenv("EMAIL_WEBHOOK_TOKEN", "hook-secret")
    monkeypatch.setattr(mailer.urllib.request, "urlopen", fake_urlopen)

    assert mailer.provider() == "webhook"
    mailer.send_otp_email("person@example.com", "246810")
    assert captured["url"] == "https://script.google.com/macros/s/abc/exec"
    assert captured["body"]["token"] == "hook-secret"
    assert captured["body"]["to"] == "person@example.com"
    assert "246810" in captured["body"]["text"]


def test_webhook_failure_is_reported_as_email_error(monkeypatch):
    class FailResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"ok": false, "error": "quota"}'

    monkeypatch.setenv("EMAIL_WEBHOOK_URL", "https://script.google.com/macros/s/abc/exec")
    monkeypatch.setattr(
        mailer.urllib.request, "urlopen",
        lambda request, timeout: FailResponse(),
    )

    with pytest.raises(mailer.EmailError):
        mailer.send_otp_email("person@example.com", "135790")


def test_brevo_sends_the_code_over_https_with_a_verified_sender(monkeypatch):
    captured = {}

    class OkResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["headers"] = {key.lower(): value for key, value in request.header_items()}
        captured["body"] = json.loads(request.data.decode())
        return OkResponse()

    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.setenv("BREVO_API_KEY", "brevo-secret-key")
    monkeypatch.setenv("MAIL_FROM", "Twiggy Genie <sender@example.com>")
    monkeypatch.setattr(mailer.urllib.request, "urlopen", fake_urlopen)

    assert mailer.provider() == "brevo"
    mailer.send_otp_email("person@example.com", "123456")
    assert captured["url"] == "https://api.brevo.com/v3/smtp/email"
    assert captured["headers"]["api-key"] == "brevo-secret-key"
    assert captured["body"]["sender"] == {"name": "Twiggy Genie", "email": "sender@example.com"}
    assert captured["body"]["to"] == [{"email": "person@example.com"}]
    assert "123456" in captured["body"]["textContent"]


def test_smtp_failure_logs_only_a_safe_reason(monkeypatch, capsys):
    class RejectedSMTP:
        def __init__(self, host, port, timeout):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def ehlo(self):
            pass

        def has_extn(self, name):
            return True

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 bad credentials")

        def send_message(self, message):
            pass

    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.setenv("MAIL_FROM", "sender@example.com")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", "sender@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "super-secret-app-password")
    monkeypatch.setattr(mailer.smtplib, "SMTP", RejectedSMTP)

    with pytest.raises(mailer.EmailError):
        mailer.send_otp_email("person@example.com", "654321")

    err = capsys.readouterr().err
    assert "email delivery failed (smtp): authentication rejected (535)" in err
    for secret in ("super-secret-app-password", "654321", "person@example.com", "sender@example.com"):
        assert secret not in err


def test_login_checks_password_first_and_then_requires_email_code(mailbox):
    h = headers()
    email = unique_email("login")
    uid = auth.create_user(PROFILE, email, "correct-horse-1")

    wrong = client.post("/api/login", headers=h, json=login_body(email, "wrong-password"))
    assert wrong.status_code == 400 and wrong.json()["error"] == "wrong email or password"
    assert mailbox == []
    assert db.one("SELECT COUNT(*) c FROM otp_challenges WHERE user_id=?", uid)["c"] == 0
    assert db.one("SELECT COUNT(*) c FROM tokens WHERE user_id=?", uid)["c"] == 0

    r = client.post("/api/login", headers=h, json=login_body(email.upper()))
    assert r.status_code == 200
    data = r.json()
    assert data["otp_required"] is True and data["challenge_id"].startswith("otp_")
    assert "token" not in data
    to, code = mailbox[-1]
    assert to == email and re.fullmatch(r"\d{6}", code)
    assert code not in r.text
    assert db.one("SELECT COUNT(*) c FROM tokens WHERE user_id=?", uid)["c"] == 0

    ok = client.post("/api/otp/verify", headers=headers(),
                     json={"challenge_id": data["challenge_id"], "code": code})
    assert ok.status_code == 200 and ok.json()["token"]


def test_new_code_invalidates_an_earlier_unused_code(mailbox):
    h = headers()
    email = unique_email("newcode")
    auth.create_user(PROFILE, email, "correct-horse-1")
    first = client.post("/api/login", headers=h, json=login_body(email)).json()
    first_code = mailbox[-1][1]
    second = client.post("/api/login", headers=h, json=login_body(email)).json()
    second_code = mailbox[-1][1]

    old = client.post("/api/otp/verify", headers=headers(),
                      json={"challenge_id": first["challenge_id"], "code": first_code})
    assert old.status_code == 400
    new = client.post("/api/otp/verify", headers=headers(),
                      json={"challenge_id": second["challenge_id"], "code": second_code})
    assert new.status_code == 200 and new.json()["token"]


def test_five_wrong_attempts_lock_the_code_even_for_the_right_value(mailbox):
    h = headers()
    email = unique_email("attempts")
    uid = auth.create_user(PROFILE, email, "correct-horse-1")
    data = client.post("/api/login", headers=h, json=login_body(email)).json()
    code = mailbox[-1][1]
    wrong = "000000" if code != "000000" else "111111"

    for i in range(4):
        resp = client.post("/api/otp/verify", headers=headers(),
                           json={"challenge_id": data["challenge_id"], "code": wrong})
        assert resp.status_code == 400
        assert f"{4 - i} attempt" in resp.json()["error"]
    fifth = client.post("/api/otp/verify", headers=headers(),
                        json={"challenge_id": data["challenge_id"], "code": wrong})
    assert fifth.status_code == 429 and "too many wrong attempts" in fifth.json()["error"]

    row = db.one("SELECT attempts, used FROM otp_challenges WHERE id=?", data["challenge_id"])
    assert row["attempts"] == 5 and row["used"] == 0
    right = client.post("/api/otp/verify", headers=headers(),
                        json={"challenge_id": data["challenge_id"], "code": code})
    assert right.status_code == 429
    assert db.one("SELECT COUNT(*) c FROM tokens WHERE user_id=?", uid)["c"] == 0


def test_expired_code_is_rejected(mailbox):
    h = headers()
    email = unique_email("expired")
    auth.create_user(PROFILE, email, "correct-horse-1")
    data = client.post("/api/login", headers=h, json=login_body(email)).json()
    code = mailbox[-1][1]
    db.run("UPDATE otp_challenges SET expires_at=? WHERE id=?",
           time.time() - 1, data["challenge_id"])
    resp = client.post("/api/otp/verify", headers=headers(),
                       json={"challenge_id": data["challenge_id"], "code": code})
    assert resp.status_code == 400 and "invalid or expired" in resp.json()["error"]


def test_resend_waits_60_seconds_resets_attempts_and_replaces_the_code(mailbox, monkeypatch):
    h = headers()
    email = unique_email("resend")
    auth.create_user(PROFILE, email, "correct-horse-1")
    codes = iter(["123456", "654321"])
    monkeypatch.setattr(otp, "_new_code", lambda: next(codes))
    data = client.post("/api/login", headers=h, json=login_body(email)).json()
    cid = data["challenge_id"]
    assert [c for _, c in mailbox] == ["123456"]

    early = client.post("/api/otp/resend", headers=headers(), json={"challenge_id": cid})
    assert early.status_code == 429 and "wait" in early.json()["error"]
    retry = int(early.headers["Retry-After"])
    assert 1 <= retry <= 60
    assert len(mailbox) == 1

    for _ in range(2):
        client.post("/api/otp/verify", headers=headers(),
                    json={"challenge_id": cid, "code": "000000"})
    assert db.one("SELECT attempts FROM otp_challenges WHERE id=?", cid)["attempts"] == 2

    db.run("UPDATE otp_challenges SET resend_at=? WHERE id=?", time.time() - 1, cid)
    sent = client.post("/api/otp/resend", headers=headers(), json={"challenge_id": cid})
    assert sent.status_code == 200
    body = sent.json()
    assert body["challenge_id"] == cid and body["otp_required"] is True
    assert 0 < body["resend_after_seconds"] <= 60
    assert 295 <= body["expires_in_seconds"] <= 300
    assert [c for _, c in mailbox] == ["123456", "654321"]
    assert "654321" not in sent.text
    row = db.one("SELECT attempts, used FROM otp_challenges WHERE id=?", cid)
    assert row["attempts"] == 0 and row["used"] == 0

    old = client.post("/api/otp/verify", headers=headers(),
                      json={"challenge_id": cid, "code": "123456"})
    assert old.status_code == 400
    new = client.post("/api/otp/verify", headers=headers(),
                      json={"challenge_id": cid, "code": "654321"})
    assert new.status_code == 200 and new.json()["token"]

    after = client.post("/api/otp/resend", headers=headers(), json={"challenge_id": cid})
    assert after.status_code == 400
    unknown = client.post("/api/otp/resend", headers=headers(),
                          json={"challenge_id": "otp_does_not_exist"})
    assert unknown.status_code == 400


def test_code_hash_depends_on_secret_key_challenge_and_email(monkeypatch):
    monkeypatch.setenv("OTP_HASH_KEY", "key-one")
    a = otp.hash_code("otp_a", "u@example.com", "123456")
    assert len(a) == 64
    assert otp.hash_code("otp_a", "u@example.com", "123456") == a
    assert otp.hash_code("otp_b", "u@example.com", "123456") != a
    assert otp.hash_code("otp_a", "other@example.com", "123456") != a
    monkeypatch.setenv("OTP_HASH_KEY", "key-two")
    assert otp.hash_code("otp_a", "u@example.com", "123456") != a


def test_email_keys_come_from_environment(monkeypatch):
    for key in ("RESEND_API_KEY", "SMTP_HOST", "MAIL_FROM"):
        monkeypatch.delenv(key, raising=False)
    assert mailer.provider() is None and not mailer.is_configured()
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    assert mailer.provider() is None  # a sender address is also required
    monkeypatch.setenv("MAIL_FROM", "Twiggy <login@example.com>")
    assert mailer.provider() == "resend"
    monkeypatch.delenv("RESEND_API_KEY")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    assert mailer.provider() == "smtp"
    monkeypatch.delenv("SMTP_HOST")
    monkeypatch.delenv("MAIL_FROM")
    assert mailer.provider() is None


def test_signup_and_login_refuse_without_email_provider(monkeypatch):
    email = unique_email("noconfig")
    monkeypatch.setattr(mailer, "is_configured", lambda: False)
    monkeypatch.setattr(mailer, "send_otp_email",
                        lambda to, code: pytest.fail("must not try to send without keys"))

    r = client.post("/api/signup", headers=headers(), json=payload(email))
    assert r.status_code == 503 and "not configured" in r.json()["error"]
    assert db.one("SELECT 1 x FROM users WHERE email=?", email) is None

    uid = auth.create_user(PROFILE, email, "correct-horse-1")
    r = client.post("/api/login", headers=headers(), json=login_body(email))
    assert r.status_code == 503
    assert db.one("SELECT COUNT(*) c FROM otp_challenges WHERE user_id=?", uid)["c"] == 0
    assert db.one("SELECT COUNT(*) c FROM tokens WHERE user_id=?", uid)["c"] == 0


def test_failed_email_does_not_leave_an_account_or_token_behind(monkeypatch):
    email = unique_email("mailfail")
    monkeypatch.setattr(mailer, "is_configured", lambda: True)

    def boom(to, code):
        raise mailer.EmailError("could not send the verification email; try again later")

    monkeypatch.setattr(mailer, "send_otp_email", boom)
    r = client.post("/api/signup", headers=headers(), json=payload(email))
    assert r.status_code == 503 and "could not send" in r.json()["error"]
    assert db.one("SELECT 1 x FROM users WHERE email=?", email) is None
    assert db.one("SELECT COUNT(*) c FROM otp_challenges WHERE email=?", email)["c"] == 0

    sent = []
    monkeypatch.setattr(mailer, "send_otp_email", lambda to, code: sent.append(code))
    retry = client.post("/api/signup", headers=headers(), json=payload(email))
    assert retry.status_code == 200 and len(sent) == 1

    email2 = unique_email("loginfail")
    uid = auth.create_user(PROFILE, email2, "correct-horse-1")
    monkeypatch.setattr(mailer, "send_otp_email", boom)
    r = client.post("/api/login", headers=headers(), json=login_body(email2))
    assert r.status_code == 503
    rows = db.all_rows("SELECT used FROM otp_challenges WHERE user_id=?", uid)
    assert rows and all(row["used"] == 1 for row in rows)
    assert db.one("SELECT COUNT(*) c FROM tokens WHERE user_id=?", uid)["c"] == 0


def test_resend_sender_uses_env_key_and_errors_hide_key_and_code(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_secret_key")
    monkeypatch.setenv("MAIL_FROM", "Twiggy <login@example.com>")
    monkeypatch.delenv("RESEND_API_URL", raising=False)

    class DummyResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"{}"

    captured = {}

    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["headers"] = {k.lower(): v for k, v in request.header_items()}
        captured["body"] = json.loads(request.data.decode())
        return DummyResponse()

    monkeypatch.setattr(mailer.urllib.request, "urlopen", fake_urlopen)
    mailer.send_otp_email("user@example.com", "135790")
    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["headers"]["authorization"] == "Bearer re_secret_key"
    assert captured["body"]["to"] == ["user@example.com"]
    assert captured["body"]["from"] == "Twiggy <login@example.com>"
    assert "135790" in captured["body"]["text"] and "5 minutes" in captured["body"]["text"]

    def fail(request, timeout=0):
        raise OSError("boom re_secret_key 135790")

    monkeypatch.setattr(mailer.urllib.request, "urlopen", fail)
    with pytest.raises(mailer.EmailError) as error:
        mailer.send_otp_email("user@example.com", "135790")
    assert "re_secret_key" not in str(error.value) and "135790" not in str(error.value)


def test_eval_token_still_works_without_otp_or_email_provider(monkeypatch):
    monkeypatch.setattr(mailer, "is_configured", lambda: False)
    r = client.post("/api/eval/token", headers=headers(), json=PROFILE)
    assert r.status_code == 200
    token = r.json()["token"]
    assert auth.user_for_token(token) is not None
