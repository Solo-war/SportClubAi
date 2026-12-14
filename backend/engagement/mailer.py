from email.message import EmailMessage
import os
import smtplib
import socket


class UncertainDeliveryError(Exception):
    """Raised when an SMTP transport fails after handoff and delivery outcome is ambiguous."""


def send_smtp_email(to_address: str, subject: str, body: str) -> None:
    """Send a plain-text email via SMTP, mapping ambiguous transport errors to UncertainDeliveryError."""
    host = os.environ.get("SMTP_HOST") or "mailpit"
    port = int(os.environ.get("SMTP_PORT") or "1025")
    sender = os.environ.get("SMTP_FROM") or "noreply@sportclubai.local"

    message = EmailMessage()
    message["From"] = sender
    message["To"] = to_address
    message["Subject"] = subject
    message.set_content(body)

    with smtplib.SMTP(host, port, timeout=5) as smtp:
        try:
            smtp.send_message(message)
        except (smtplib.SMTPServerDisconnected, TimeoutError, socket.timeout) as exc:
            close_fn = getattr(smtp, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except OSError:
                    pass
            detail = str(exc) or exc.__class__.__name__
            raise UncertainDeliveryError(detail) from exc
