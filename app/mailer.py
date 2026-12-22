"""Email delivery for one-time login codes.

All credentials come from environment variables. Choose one provider:
  Resend: RESEND_API_KEY + MAIL_FROM
  SMTP:   SMTP_HOST (+ optional SMTP_PORT, SMTP_USER, SMTP_PASSWORD) + MAIL_FROM

Verification codes are never logged. Errors raised here are safe to show to the
user and never contain the code.
"""
import json
import os
import smtplib
import ssl
import urllib.request
from email.message import EmailMessage


class EmailError(Exception):
    """Email could not be sent (or is not configured). Safe to show to the user."""


def provider() -> str | None:
    """Which email provider is configured, or None when keys are missing."""
    has_sender = bool(os.getenv("MAIL_FROM", "").strip())
    if has_sender and os.getenv("RESEND_API_KEY", "").strip():
        return "resend"
    if has_sender and os.getenv("SMTP_HOST", "").strip():
        return "smtp"
    return None


def is_configured() -> bool:
    return provider() is not None


def message_text(code: str) -> str:
    return (
        f"Your Twiggy Genie verification code is {code}.\n\n"
        "It expires in 5 minutes and can be used once. If you did not try to log in, "
        "you can ignore this email.\n"
    )


def _send_resend(to_email: str, code: str) -> None:
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    sender = os.getenv("MAIL_FROM", "").strip()
    payload = json.dumps({
        "from": sender,
        "to": [to_email],
        "subject": "Your Twiggy Genie login code",
        "text": message_text(code),
    }).encode("utf-8")
    request = urllib.request.Request(
        os.getenv("RESEND_API_URL", "https://api.resend.com/emails").strip(),
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "TwiggyGenie/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            response.read()
    except Exception:
        raise EmailError("could not send the verification email; try again later") from None


def _send_smtp(to_email: str, code: str) -> None:
    host = os.getenv("SMTP_HOST", "").strip()
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    sender = os.getenv("MAIL_FROM", "").strip()
    message = EmailMessage()
    message["Subject"] = "Your Twiggy Genie login code"
    message["From"] = sender
    message["To"] = to_email
    message.set_content(message_text(code))
    try:
        port = int(os.getenv("SMTP_PORT", "587") or "587")
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=15, context=ssl.create_default_context()) as server:
                if user:
                    server.login(user, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.ehlo()
                if server.has_extn("starttls"):
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                if user:
                    server.login(user, password)
                server.send_message(message)
    except Exception:
        raise EmailError("could not send the verification email; try again later") from None


def send_otp_email(to_email: str, code: str) -> None:
    """Send the code to the user's email using environment-configured credentials."""
    kind = provider()
    if kind == "resend":
        _send_resend(to_email, code)
    elif kind == "smtp":
        _send_smtp(to_email, code)
    else:
        raise EmailError("email verification is not configured")
