"""Only explicitly requested invitations leave the app, over authenticated TLS."""

import asyncio
import smtplib
import ssl
from email.message import EmailMessage

from app.core.config import Settings


def _send(config: Settings, recipient: str, code: str):
    message = EmailMessage()
    message["From"] = config.SMTP_FROM
    message["To"] = recipient
    message["Subject"] = "Your NovaKnowledge invitation"
    message.set_content(
        "Sign in to NovaKnowledge with this email address and choose Join with code. "
        f"This private code expires in 48 hours.\n\n{code}\n\nIgnore unexpected invitations."
    )
    with smtplib.SMTP_SSL(
        config.SMTP_HOST, config.SMTP_PORT, timeout=10, context=ssl.create_default_context()
    ) as client:
        if config.SMTP_USER:
            client.login(config.SMTP_USER, config.SMTP_PASSWORD)
        client.send_message(message)


async def deliver(config: Settings, recipient: str, code: str) -> str:
    if not config.SMTP_HOST or not config.SMTP_FROM:
        return "unconfigured"
    try:
        await asyncio.to_thread(_send, config, recipient, code)
    except (OSError, ValueError, smtplib.SMTPException):
        return "failed"
    return "sent"
