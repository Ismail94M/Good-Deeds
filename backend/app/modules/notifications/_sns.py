"""Amazon SES bounce/complaint handling via an SNS webhook (M6B, docs/M6B-DESIGN.md §10, D145).

This is the one unauthenticated inbound endpoint, so every message is treated as hostile:

1. The ``TopicArn`` must equal the configured ``GD_SES_SNS_TOPIC_ARN`` (the webhook is disabled
   when that is unset) — nothing else can feed the suppression list.
2. The SNS signature is verified against Amazon's signing certificate; the certificate URL must
   be an ``sns.<region>.amazonaws.com`` HTTPS host (an SSRF guard), and the cert is cached.
3. Only then is the body acted on: a bounce/complaint suppresses the affected address, and a
   subscription confirmation is confirmed by fetching its (host-checked) ``SubscribeURL``.

Nothing is written before the signature passes.
"""

import base64
import json
import logging
import re
from typing import Any

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.x509 import load_pem_x509_certificate
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.notifications._email import suppress
from app.modules.notifications.models import EmailSuppressionReason, EmailSuppressionSource

logger = logging.getLogger("app.email.sns")

# SNS endpoints only: scheme https and this exact host shape (SSRF guard).
_AWS_HOST = re.compile(r"^sns\.[a-z0-9-]+\.amazonaws\.com$")
# Canonical signing fields per message type (order matters).
_FIELDS = {
    "Notification": ("Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type"),
    "SubscriptionConfirmation": (
        "Message",
        "MessageId",
        "SubscribeURL",
        "Timestamp",
        "Token",
        "TopicArn",
        "Type",
    ),
    "UnsubscribeConfirmation": (
        "Message",
        "MessageId",
        "SubscribeURL",
        "Timestamp",
        "Token",
        "TopicArn",
        "Type",
    ),
}
_cert_cache: dict[str, Any] = {}


def _aws_https(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, TypeError):
        return False
    host = parsed.host
    return parsed.scheme == "https" and bool(_AWS_HOST.match(host))


def _canonical(message: dict[str, Any]) -> bytes:
    fields = _FIELDS.get(message.get("Type", ""))
    if fields is None:
        raise ValueError("unknown SNS message type")
    parts = []
    for key in fields:
        if key in message and message[key] is not None:
            parts.append(f"{key}\n{message[key]}\n")
    return "".join(parts).encode()


async def _signing_cert(url: str) -> Any:
    if not _aws_https(url) or not url.endswith(".pem"):
        raise ValueError("bad SigningCertURL")
    if url not in _cert_cache:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(url)
            resp.raise_for_status()
        _cert_cache[url] = load_pem_x509_certificate(resp.content)
    return _cert_cache[url]


async def verify_signature(message: dict[str, Any]) -> bool:
    """Verify the SNS signature against Amazon's certificate. False on any problem."""
    try:
        cert = await _signing_cert(message["SigningCertURL"])
        signature = base64.b64decode(message["Signature"])
        algorithm = hashes.SHA256() if message.get("SignatureVersion") == "2" else hashes.SHA1()
        cert.public_key().verify(signature, _canonical(message), padding.PKCS1v15(), algorithm)
        return True
    except (KeyError, ValueError, InvalidSignature, httpx.HTTPError, TypeError) as exc:
        logger.warning("SNS signature verification failed: %s", exc)
        return False


def _recipients(ses_message: dict[str, Any]) -> list[str]:
    """Email addresses to suppress from a bounce (permanent only) or complaint."""
    kind = ses_message.get("notificationType") or ses_message.get("eventType")
    if kind == "Bounce":
        bounce = ses_message.get("bounce", {})
        if bounce.get("bounceType") != "Permanent":
            return []
        return [
            r["emailAddress"] for r in bounce.get("bouncedRecipients", []) if "emailAddress" in r
        ]
    if kind == "Complaint":
        complaint = ses_message.get("complaint", {})
        return [
            r["emailAddress"]
            for r in complaint.get("complainedRecipients", [])
            if "emailAddress" in r
        ]
    return []


async def handle_message(session: AsyncSession, settings: Settings, body: dict[str, Any]) -> str:
    """Process one SNS envelope. Returns a short status word; never raises on bad input."""
    topic = settings.ses_sns_topic_arn
    if not topic or body.get("TopicArn") != topic:
        return "ignored_topic"
    if not await verify_signature(body):
        return "bad_signature"

    kind = body.get("Type")
    if kind in ("SubscriptionConfirmation", "UnsubscribeConfirmation"):
        subscribe_url = body.get("SubscribeURL", "")
        if _aws_https(subscribe_url):
            async with httpx.AsyncClient(timeout=10) as client:
                await client.get(subscribe_url)
            return "subscription_confirmed"
        return "bad_subscribe_url"

    if kind == "Notification":
        try:
            ses_message = json.loads(body.get("Message", "{}"))
        except (ValueError, TypeError):
            return "bad_message"
        reason = (
            EmailSuppressionReason.COMPLAINT
            if ses_message.get("notificationType") == "Complaint"
            else EmailSuppressionReason.BOUNCE
        )
        count = 0
        for address in _recipients(ses_message):
            await suppress(session, address, reason, EmailSuppressionSource.SES_SNS)
            count += 1
        return f"suppressed_{count}"

    return "ignored_type"
