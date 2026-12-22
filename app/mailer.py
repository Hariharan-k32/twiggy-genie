"""Email delivery for one-time login codes.

All credentials come from environment variables. Choose one provider:
  Webhook: EMAIL_WEBHOOK_URL (+ optional EMAIL_WEBHOOK_TOKEN) (HTTPS, works on
           Render free). Any HTTPS endpoint that accepts the JSON body
           {"token", "to", "subject", "text"} and answers {"ok": true}.
  Resend: RESEND_API_KEY + MAIL_FROM (HTTPS, works on Render free)
  Brevo:  BREVO_API_KEY + MAIL_FROM (HTTPS, works on Render free)
  SMTP:   SMTP_HOST (+ optional SMTP_PORT, SMTP_USER, SMTP_PASSWORD) + MAIL_FROM
          (Render free web services block SMTP ports 25/465/587, so SMTP only
          works on a paid Render instance or another host.)

Verification codes are never logged. Errors raised here are safe to show to the
user and never contain the code.
"""
import json
import os
import smtplib
import socket
import ssl
import sys
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import parseaddr


class EmailError(Exception):
    """Email could not be sent (or is not configured). Safe to show to the user."""


def provider() -> str | None:
    """Which email provider is configured, or None when keys are missing."""
    if os.getenv("EMAIL_WEBHOOK_URL", "").strip():
        return "webhook"
    has_sender = bool(os.getenv("MAIL_FROM", "").strip())
    if has_sender and os.getenv("RESEND_API_KEY", "").strip():
        return "resend"
    if has_sender and os.getenv("BREVO_API_KEY", "").strip():
        return "brevo"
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


def _safe_reason(error: Exception) -> str:
    """A short diagnostic category, never the exception text (which may contain secrets)."""
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, urllib.error.URLError):
        reason = error.reason
        if isinstance(reason, socket.gaierror):
            return "DNS lookup failed"
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return "timed out"
        if isinstance(reason, ssl.SSLError):
            return "TLS failed"
        return f"network error ({type(reason).__name__})"
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return f"authentication rejected ({error.smtp_code})"
    if isinstance(error, smtplib.SMTPSenderRefused):
        return f"sender refused ({error.smtp_code})"
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return "recipient refused"
    if isinstance(error, smtplib.SMTPConnectError):
        return f"connect failed ({error.smtp_code})"
    if isinstance(error, smtplib.SMTPServerDisconnected):
        return "server disconnected"
    if isinstance(error, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "timed out"
    if isinstance(error, ConnectionRefusedError):
        return "connection refused"
    if isinstance(error, ssl.SSLError):
        return "TLS failed"
    return type(error).__name__


def _log_failure(provider_name: str, error: Exception) -> None:
    """Write a safe failure category to the server log.
    Never logs the code, password, recipient, sender or the raw exception text."""
    print(f"email delivery failed ({provider_name}): {_safe_reason(error)}",
          file=sys.stderr, flush=True)


def _send_webhook(to_email: str, code: str) -> None:
    """POST the code to an HTTPS endpoint (for example a Google Apps Script web app).

    The endpoint gets {"token", "to", "subject", "text"} and answers {"ok": true}.
    """
    url = os.getenv("EMAIL_WEBHOOK_URL", "").strip()
    token = os.getenv("EMAIL_WEBHOOK_TOKEN", "").strip()
    if not url:
        raise EmailError("email verification is not configured")
    payload = json.dumps({
        "token": token,
        "to": to_email,
        "subject": "Your Twiggy Genie login code",
        "text": message_text(code),
    }).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "TwiggyGenie/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read()
    except Exception as error:
        _log_failure("webhook", error)
        raise EmailError("could not send the verification email; try again later") from None
    try:
        result = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        result = {}
    if isinstance(result, dict) and result.get("ok") is False:
        _log_failure("webhook", RuntimeError("endpoint reported failure"))
        raise EmailError("could not send the verification email; try again later")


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
    except Exception as error:
        _log_failure("resend", error)
        raise EmailError("could not send the verification email; try again later") from None


def _send_brevo(to_email: str, code: str) -> None:
    api_key = os.getenv("BREVO_API_KEY", "").strip()
    sender_name, sender_email = parseaddr(os.getenv("MAIL_FROM", "").strip())
    if not sender_email:
        raise EmailError("email verification is not configured")
    payload = json.dumps({
        "sender": {"name": sender_name or "Twiggy Genie", "email": sender_email},
        "to": [{"email": to_email}],
        "subject": "Your Twiggy Genie login code",
        "textContent": message_text(code),
    }).encode("utf-8")
    request = urllib.request.Request(
        os.getenv("BREVO_API_URL", "https://api.brevo.com/v3/smtp/email").strip(),
        data=payload,
        method="POST",
        headers={
            "api-key": api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "TwiggyGenie/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            response.read()
    except Exception as error:
        _log_failure("brevo", error)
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
    except Exception as error:
        _log_failure("smtp", error)
        raise EmailError("could not send the verification email; try again later") from None


def send_otp_email(to_email: str, code: str) -> None:
    """Send the code to the user's email using environment-configured credentials."""
    kind = provider()
    if kind == "webhook":
        _send_webhook(to_email, code)
    elif kind == "resend":
        _send_resend(to_email, code)
    elif kind == "brevo":
        _send_brevo(to_email, code)
    elif kind == "smtp":
        _send_smtp(to_email, code)
    else:
        raise EmailError("email verification is not configured")
