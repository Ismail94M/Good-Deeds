"""Email sending behind a small interface (M6B, docs/M6B-DESIGN.md §2, §10).

Like ``core/sms.py``: a ``console`` provider for development and an ``smtp`` provider for
production (Amazon SES, Mumbai, over SMTP). The SMTP send uses the stdlib, run off the event
loop with ``asyncio.to_thread`` (the pattern used for argon2 and storage), so no async-SMTP
dependency is added.

Callers build an :class:`OutgoingEmail` and call ``provider.send(...)``. Success returns a
provider message id; failure raises :class:`EmailSendError` with ``permanent`` set, so the send
job can tell a hard failure (give up, maybe suppress) from a transient one (retry). Header
values are validated for CR/LF so nothing can inject extra headers (SEC).
"""

import asyncio
import logging
import smtplib
import ssl
import uuid
from dataclasses import dataclass, field
from email.message import EmailMessage as _StdEmailMessage
from email.utils import make_msgid
from typing import Protocol

from app.core.config import Settings, get_settings

logger = logging.getLogger("app.email")

# A From for the console provider when none is configured (development only).
_DEV_FROM = "Good Deeds <no-reply@localhost>"


class EmailSendError(Exception):
    """A send failed. ``permanent`` True = do not retry (bad address / 5xx); False = transient."""

    def __init__(self, message: str, *, permanent: bool) -> None:
        super().__init__(message)
        self.permanent = permanent


def _check_header(value: str, name: str) -> str:
    """Reject CR/LF (and NUL) so a value can't inject extra headers (SEC)."""
    if any(c in value for c in ("\r", "\n", "\x00")):
        raise EmailSendError(f"illegal character in {name}", permanent=True)
    return value


@dataclass(frozen=True)
class OutgoingEmail:
    """One email to send. ``to`` is a bare address; subject/body are rendered from ids by the
    caller (no secrets, no other members — D101). ``headers`` carries e.g. List-Unsubscribe."""

    to: str
    subject: str
    text_body: str
    html_body: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check_header(self.to, "recipient")
        _check_header(self.subject, "subject")
        for key, val in self.headers.items():
            _check_header(key, "header name")
            _check_header(val, "header value")


class EmailProvider(Protocol):
    async def send(self, email: OutgoingEmail) -> str: ...


def _build_message(email: OutgoingEmail, sender: str, reply_to: str) -> _StdEmailMessage:
    msg = _StdEmailMessage()
    msg["From"] = sender
    msg["To"] = email.to
    msg["Subject"] = email.subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["Message-ID"] = make_msgid()
    for key, val in email.headers.items():
        msg[key] = val
    msg.set_content(email.text_body)
    if email.html_body is not None:
        msg.add_alternative(email.html_body, subtype="html")
    return msg


class ConsoleEmailProvider:
    """Development only: logs the email (recipient masked) and keeps the last one per address."""

    def __init__(self) -> None:
        self.sent: dict[str, OutgoingEmail] = {}

    async def send(self, email: OutgoingEmail) -> str:
        self.sent[email.to] = email
        logger.warning("DEV EMAIL to %s: %s", _mask(email.to), email.subject)
        return f"console-{uuid.uuid4()}"


class SmtpEmailProvider:
    """Production: send through an SMTP relay (Amazon SES). Runs the blocking stdlib client off
    the event loop. Classifies 5xx / refused recipients as permanent, connection/other as
    transient so the job retries them."""

    def __init__(self, settings: Settings) -> None:
        self._host = settings.smtp_host
        self._port = settings.smtp_port
        self._username = settings.smtp_username
        self._password = settings.smtp_password
        self._starttls = settings.smtp_starttls
        self._from = settings.email_from
        self._reply_to = settings.email_reply_to

    def _send_sync(self, msg: _StdEmailMessage) -> None:
        context = ssl.create_default_context()
        try:
            if self._starttls:
                with smtplib.SMTP(self._host, self._port, timeout=30) as client:
                    client.starttls(context=context)
                    client.login(self._username, self._password)
                    client.send_message(msg)
            else:
                with smtplib.SMTP_SSL(
                    self._host, self._port, timeout=30, context=context
                ) as client:
                    client.login(self._username, self._password)
                    client.send_message(msg)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused) as exc:
            raise EmailSendError(f"recipient/sender refused: {exc}", permanent=True) from exc
        except smtplib.SMTPResponseException as exc:
            # 5xx = permanent, 4xx = transient.
            permanent = 500 <= exc.smtp_code < 600
            raise EmailSendError(f"smtp {exc.smtp_code}", permanent=permanent) from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise EmailSendError(f"smtp transport error: {exc}", permanent=False) from exc

    async def send(self, email: OutgoingEmail) -> str:
        msg = _build_message(email, self._from, self._reply_to)
        await asyncio.to_thread(self._send_sync, msg)
        return str(msg["Message-ID"])


def _mask(address: str) -> str:
    local, _, domain = address.partition("@")
    shown = local[:2] + "*" * max(0, len(local) - 2)
    return f"{shown}@{domain}" if domain else shown


_console = ConsoleEmailProvider()


def get_email_provider() -> EmailProvider:
    """FastAPI/worker dependency. Add real providers before launch (SES SMTP is ``smtp``)."""
    settings = get_settings()
    if settings.email_provider == "console":
        if not settings.is_local:  # also enforced by Settings validation
            raise RuntimeError("The console email provider is for development only")
        return _console
    if settings.email_provider == "smtp":
        return SmtpEmailProvider(settings)
    raise RuntimeError(f"Unknown email provider {settings.email_provider!r}")


def sender_address() -> str:
    """The configured From, or a development fallback for the console provider."""
    return get_settings().email_from or _DEV_FROM
