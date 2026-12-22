"""Tests for the demo UPI payment panel (C9): server total, QR, placeholder UPI ID and simulate."""
import os
import re
import urllib.parse
from pathlib import Path

os.environ.setdefault("DB_PATH", ":memory:")

import pytest
from starlette.testclient import TestClient

from app import auth, db, payments, server, shop

ROOT = Path(__file__).resolve().parent.parent
db.init()
PROFILE = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500}
client = TestClient(server.app)


def user_with_token():
    uid = auth.create_user(PROFILE)
    return uid, {"Authorization": f"Bearer {auth.issue_token(uid)}"}


def open_dish(city="Bengaluru"):
    return db.one("SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                  "WHERE r.city=? AND r.is_open AND d.price<500 LIMIT 1", city)["id"]


def place_order(user_id, quantity=1):
    shop.add_to_cart(user_id, open_dish(), quantity)
    preview = shop.preview_order(user_id)
    return shop.place_order(user_id, preview["confirmation_id"],
                            confirm_high_value=preview["needs_high_value_confirmation"])


def query(link):
    assert link.startswith("upi://pay?")
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(link).query).items()}


def test_payment_uses_server_total_placeholder_upi_and_local_qr(monkeypatch):
    monkeypatch.delenv("DEMO_UPI_ID", raising=False)
    uid, auth_headers = user_with_token()
    order = place_order(uid)

    r = client.get(f"/api/orders/{order['order_id']}/payment", headers=auth_headers)
    assert r.status_code == 200
    info = r.json()
    assert info["order_id"] == order["order_id"]
    assert info["amount"] == order["total"] and info["currency"] == "INR"
    assert info["status"] == "PENDING" and info["status_label"] == "Payment pending (demo)"
    assert info["demo_notice"] == "DEMO: do not send money"
    assert info["upi_id"] == payments.DEFAULT_UPI_ID == "demo.twiggy@upi"
    assert "demo" in info["upi_id"]  # clearly a placeholder, not a real payee
    params = query(info["upi_link"])
    assert params["pa"] == info["upi_id"]
    assert params["am"] == f"{order['total']}.00" and params["cu"] == "INR"
    assert "DEMO" in params["pn"]
    assert info["qr_url"].startswith("/api/payments/qr/")

    qr = client.get(info["qr_url"])
    assert qr.status_code == 200
    assert qr.headers["content-type"].startswith("image/svg+xml")
    assert qr.headers.get("cache-control") == "no-store"
    assert qr.text.startswith("<svg") and "<path" in qr.text
    lowered = qr.text.lower()
    assert "<script" not in lowered and " href=" not in lowered and "xlink:href" not in lowered
    # The only URL is the SVG XML namespace, not an external asset.
    assert 'xmlns="http://www.w3.org/2000/svg"' in lowered
    assert lowered.replace('xmlns="http://www.w3.org/2000/svg"', "").count("http") == 0
    assert client.get("/api/payments/qr/not-a-real-token").status_code == 404


def test_qr_encodes_the_exact_demo_upi_link(monkeypatch):
    uid, auth_headers = user_with_token()
    order = place_order(uid)
    info = client.get(f"/api/orders/{order['order_id']}/payment", headers=auth_headers).json()
    seen = {}
    real_make = payments.segno.make

    def spy(data, **kwargs):
        seen["data"] = data
        return real_make(data, **kwargs)

    monkeypatch.setattr(payments.segno, "make", spy)
    token = info["qr_url"].rsplit("/", 1)[-1]
    svg = payments.qr_svg(token)
    assert svg and svg.startswith("<svg")
    assert seen["data"] == info["upi_link"]
    assert payments.qr_svg(token + "x") is None
    assert payments.qr_svg("") is None


def test_simulate_marks_demo_paid_ignores_tampering_and_stores_no_credentials(monkeypatch):
    monkeypatch.delenv("DEMO_UPI_ID", raising=False)
    uid, auth_headers = user_with_token()
    order = place_order(uid)
    info = client.get(f"/api/orders/{order['order_id']}/payment", headers=auth_headers).json()

    # A tampered client tries to lower the amount or sneak in PIN/card/bank details.
    tampered = {"amount": 1, "pin": "482913", "card": "4111111111111111", "cvv": "123",
                "bank": "Demo Bank", "upi_pin": "9999"}
    r = client.post(f"/api/orders/{order['order_id']}/payment/simulate",
                    headers=auth_headers, json=tampered)
    assert r.status_code == 200
    paid = r.json()
    assert paid["status"] == "DEMO_PAID" and paid["status_label"] == "Demo paid"
    assert paid["amount"] == order["total"] == info["amount"]
    assert query(paid["upi_link"])["am"] == f"{order['total']}.00"
    assert paid["paid_at"] is not None
    assert paid["qr_url"] == info["qr_url"]

    row = db.one("SELECT * FROM payments WHERE order_id=?", order["order_id"])
    assert row["amount"] == order["total"] and row["status"] == "DEMO_PAID"
    columns = set(row.keys())
    assert not any(any(word in c.lower() for word in ("pin", "card", "cvv", "bank"))
                   for c in columns)
    stored = " ".join(str(row[c]) for c in row.keys())
    for secret in ("482913", "4111111111111111", "Demo Bank", "9999"):
        assert secret not in stored

    # Simulating again is harmless and keeps the same paid record.
    again = client.post(f"/api/orders/{order['order_id']}/payment/simulate", headers=auth_headers)
    assert again.status_code == 200 and again.json()["status"] == "DEMO_PAID"
    assert again.json()["paid_at"] == paid["paid_at"]

    orders = client.get("/api/orders", headers=auth_headers).json()["orders"]
    assert orders[0]["order_id"] == order["order_id"]
    assert orders[0]["payment_status"] == "DEMO_PAID"
    assert orders[0]["payment_label"] == "Demo paid"


def test_payments_are_private_and_cancelled_orders_cannot_be_paid():
    owner, owner_headers = user_with_token()
    _, other_headers = user_with_token()
    order = place_order(owner)
    oid = order["order_id"]

    assert client.get(f"/api/orders/{oid}/payment").status_code == 401
    assert client.post(f"/api/orders/{oid}/payment/simulate").status_code == 401
    assert client.get(f"/api/orders/{oid}/payment", headers=other_headers).status_code == 404
    assert client.post(f"/api/orders/{oid}/payment/simulate", headers=other_headers).status_code == 404
    assert client.get("/api/orders/999999/payment", headers=owner_headers).status_code == 404
    assert db.one("SELECT * FROM payments WHERE order_id=?", oid) is None

    second = place_order(owner)
    shop.cancel_order(owner, second["order_id"])
    info = client.get(f"/api/orders/{second['order_id']}/payment", headers=owner_headers)
    assert info.status_code == 200 and info.json()["cancelled"] is True
    blocked = client.post(f"/api/orders/{second['order_id']}/payment/simulate",
                          headers=owner_headers, json={})
    assert blocked.status_code == 400 and "cancelled" in blocked.json()["error"]
    row = db.one("SELECT status FROM payments WHERE order_id=?", second["order_id"])
    assert row["status"] == "PENDING"


def test_placeholder_upi_id_can_be_set_from_env_with_safe_fallback(monkeypatch):
    monkeypatch.setenv("DEMO_UPI_ID", "twiggy.demo@example")
    uid, auth_headers = user_with_token()
    order = place_order(uid)
    info = client.get(f"/api/orders/{order['order_id']}/payment", headers=auth_headers).json()
    assert info["upi_id"] == "twiggy.demo@example"
    assert query(info["upi_link"])["pa"] == "twiggy.demo@example"

    monkeypatch.setenv("DEMO_UPI_ID", "not a valid upi id")
    assert payments.demo_upi_id() == payments.DEFAULT_UPI_ID
    assert payments.DEFAULT_UPI_ID.endswith("@upi")


def test_ui_shows_demo_notice_and_simulate_without_asking_for_sensitive_details():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "DEMO: do not send money" in html
    assert "Simulate payment" in html and "Demo paid" in script
    assert "Placeholder UPI ID" in html and "payQr" in html and "payUpiLink" in html
    assert "upi://pay?" in script
    assert "openPayment(event.order_id)" in script  # opens right after an order is confirmed
    modal = html[html.index('id="payModal"'):]
    modal = modal[:modal.index("</body>")]
    assert "DEMO: do not send money" in modal
    # The demo never asks for a PIN, card or bank details: the panel has no input fields at all.
    for tag in ("<input", "<select", "<textarea", "<form", "contenteditable"):
        assert tag not in modal.lower(), tag
    assert "never ask for your UPI PIN, card or bank details" in modal
    # The simulate request sends an empty JSON body, no credentials.
    assert "/payment/simulate`, {})" in script
    # No real payment provider or external asset is referenced.
    for name in ("razorpay", "paytm", "phonepe", "gpay", "google pay", "bhim"):
        assert name not in html.lower() and name not in script.lower()
