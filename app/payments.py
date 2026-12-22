"""Demo UPI payments after an order is confirmed.

No real money moves. The server calculates the amount from the stored order,
builds a upi://pay link with a placeholder UPI ID, renders a local QR code and
offers a "Simulate payment" action that only marks the order "Demo paid".
We never ask for, accept or store a UPI PIN, card number, CVV or bank details.
"""
import io
import os
import re
import secrets
import time
import urllib.parse

import segno

from app import db
from app.rules import ShopError

DEFAULT_UPI_ID = "demo.twiggy@upi"
DEMO_NOTICE = "DEMO: do not send money"
PAYEE_NAME = "Twiggy Genie DEMO"
UPI_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{2,256}@[A-Za-z0-9.-]{2,64}$")
STATUS_LABELS = {"PENDING": "Payment pending (demo)", "DEMO_PAID": "Demo paid"}


def demo_upi_id() -> str:
    """Placeholder UPI ID, configurable with DEMO_UPI_ID; never a real payee by default."""
    value = os.getenv("DEMO_UPI_ID", "").strip() or DEFAULT_UPI_ID
    return value if UPI_ID_PATTERN.fullmatch(value) else DEFAULT_UPI_ID


def upi_link(amount: int, upi_id: str, note: str) -> str:
    """Build a standard UPI intent link for the demo payee and server-side amount."""
    params = {
        "pa": upi_id,
        "pn": PAYEE_NAME,
        "am": f"{int(amount)}.00",
        "cu": "INR",
        "tn": note,
    }
    return "upi://pay?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote, safe="@")


def _order_row(user_id: int, order_id: int):
    row = db.one("SELECT id, user_id, total, cancelled FROM orders WHERE id=? AND user_id=?",
                 order_id, user_id)
    if row is None:
        raise ShopError("order not found")
    return row


def _payment_row(order_id: int):
    return db.one("SELECT * FROM payments WHERE order_id=?", order_id)


def payment_info(user_id: int, order_id: int) -> dict:
    """Return the demo payment details for one of the user's orders, creating the row on first read.
    The amount always comes from the stored order total, never from the browser."""
    with db.lock:
        order = _order_row(user_id, order_id)
        row = _payment_row(order_id)
        if row is None:
            db.run("INSERT INTO payments(order_id, user_id, amount, status, upi_id, qr_token, "
                   "created_at, paid_at) VALUES(?,?,?,?,?,?,?,NULL)",
                   order_id, user_id, int(order["total"]), "PENDING", demo_upi_id(),
                   secrets.token_urlsafe(24), time.time())
            row = _payment_row(order_id)
    status = row["status"]
    note = f"Twiggy Genie demo order {order_id}"
    return {
        "order_id": int(order_id),
        "amount": int(row["amount"]),
        "currency": "INR",
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        "upi_id": row["upi_id"],
        "payee_name": PAYEE_NAME,
        "upi_link": upi_link(row["amount"], row["upi_id"], note),
        "qr_url": f"/api/payments/qr/{row['qr_token']}",
        "demo_notice": DEMO_NOTICE,
        "cancelled": bool(order["cancelled"]),
        "paid_at": row["paid_at"],
    }


def simulate_payment(user_id: int, order_id: int) -> dict:
    """Mark a demo payment as paid. Takes no amount or credentials from the caller."""
    with db.lock:
        order = _order_row(user_id, order_id)
        if order["cancelled"]:
            raise ShopError("cancelled orders cannot be paid")
        payment_info(user_id, order_id)  # make sure the row exists
        row = _payment_row(order_id)
        if row["status"] != "DEMO_PAID":
            db.run("UPDATE payments SET status='DEMO_PAID', paid_at=? WHERE order_id=?",
                   time.time(), order_id)
    return payment_info(user_id, order_id)


def qr_svg(token: str) -> str | None:
    """Local QR code for the demo UPI link, looked up by the payment's unguessable token."""
    if not token or len(token) > 80:
        return None
    row = db.one("SELECT * FROM payments WHERE qr_token=?", token)
    if row is None:
        return None
    link = upi_link(row["amount"], row["upi_id"], f"Twiggy Genie demo order {row['order_id']}")
    qr = segno.make(link, error="m")
    out = io.BytesIO()
    qr.save(out, kind="svg", scale=4, border=2, xmldecl=False, svgns=True, nl=False)
    return out.getvalue().decode("utf-8")
