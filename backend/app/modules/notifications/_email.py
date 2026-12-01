"""Email delivery for notifications (M6B, docs/M6B-DESIGN.md §3, §4, §6, §10).

A notification row already exists for the recipient (M6A); this adds a delivery *beside* it.
``enqueue_*`` writes a ``notification_deliveries`` row (one per in-app group, D151) in the
handler's transaction. The send job (``jobs.send_email``) later claims due rows with
``FOR UPDATE SKIP LOCKED``, applies full eligibility at send time (per-category opt-out,
verification gate, suppression, per-recipient daily cap), renders from ids (no stored PII,
D150), sends through ``core.email`` and records the result with backoff retries.

Account-safety email (password-changed, verification) is transactional: it ignores the opt-out,
the verification gate and the daily cap, but still honours suppression. The verification token
is minted at send time via ``identity.service`` so no plaintext token is ever stored.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.email import EmailProvider, EmailSendError, OutgoingEmail
from app.core.errors import AppError
from app.core.security import constant_time_equal, keyed_hash
from app.modules.identity import service as identity
from app.modules.notifications._limits import NotificationsConfig
from app.modules.notifications._write import ist_day
from app.modules.notifications.models import (
    EMAIL_TRANSACTIONAL,
    EMAIL_VERIFICATION_KIND,
    SIGNUP_EXISTS_KIND,
    EmailCategory,
    EmailDeliveryStatus,
    EmailSuppression,
    EmailSuppressionReason,
    EmailSuppressionSource,
    NotificationDailyEmailCount,
    NotificationDelivery,
    NotificationEmailPreference,
    NotificationKind,
)

# ------------------------------------------------------------------ addresses / suppression


def address_hash(address: str) -> str:
    """Keyed hash of an email, for the suppression list (no plaintext stored, D150)."""
    return keyed_hash("email", address.strip().lower())


async def is_suppressed(session: AsyncSession, address: str) -> bool:
    found = await session.scalar(
        select(EmailSuppression.address_hash).where(
            EmailSuppression.address_hash == address_hash(address)
        )
    )
    return found is not None


async def suppress(
    session: AsyncSession,
    address: str,
    reason: EmailSuppressionReason,
    source: EmailSuppressionSource,
) -> None:
    """Add an address to the suppression list (idempotent)."""
    await session.execute(
        insert(EmailSuppression)
        .values(address_hash=address_hash(address), reason=reason, source=source)
        .on_conflict_do_nothing(index_elements=["address_hash"])
    )


# --------------------------------------------------------------------------- preferences


async def email_category_enabled(
    session: AsyncSession,
    user_id: uuid.UUID,
    category: EmailCategory,
    config: NotificationsConfig,
) -> bool:
    """The person's email choice for ``category``, else the config default. Locked: always on."""
    rule = config.email.categories[category]
    if rule.locked:
        return True
    chosen = await session.scalar(
        select(NotificationEmailPreference.enabled).where(
            NotificationEmailPreference.user_id == user_id,
            NotificationEmailPreference.email_category == category,
        )
    )
    return rule.default if chosen is None else chosen


async def set_email_preference(
    session: AsyncSession, user_id: uuid.UUID, category: EmailCategory, enabled: bool
) -> None:
    """Upsert a per-category email preference. A locked category can't be switched off (D143)."""
    await session.execute(
        insert(NotificationEmailPreference)
        .values(user_id=user_id, email_category=category, enabled=enabled)
        .on_conflict_do_update(
            index_elements=["user_id", "email_category"],
            set_={"enabled": enabled, "updated_at": func.now()},
        )
    )


# Member-facing labels for the four email categories (D149).
EMAIL_CATEGORY_LABELS: dict[EmailCategory, tuple[str, str]] = {
    EmailCategory.ACCOUNT_SAFETY: (
        "Account & safety",
        "Security emails such as password changes and email verification. Always on.",
    ),
    EmailCategory.RECOGNITION: (
        "Recognitions & titles",
        "When someone recognises you, or you earn a Kindness Hero title.",
    ),
    EmailCategory.REVIEWS: ("Reviews", "Updates about reviews that involve you."),
    EmailCategory.MODERATION: ("Moderation", "When your content is removed after a review."),
}


@dataclass(frozen=True)
class EmailCategoryView:
    id: str
    label: str
    description: str
    on: bool
    locked: bool


async def email_preferences(
    session: AsyncSession, user_id: uuid.UUID, config: NotificationsConfig
) -> list[EmailCategoryView]:
    """The person's email settings: one row per category, with its current on/off and locked."""
    views: list[EmailCategoryView] = []
    for category in EmailCategory:
        rule = config.email.categories[category]
        on = await email_category_enabled(session, user_id, category, config)
        label, description = EMAIL_CATEGORY_LABELS[category]
        views.append(EmailCategoryView(category.value, label, description, on, rule.locked))
    return views


async def update_email_preference(
    session: AsyncSession,
    user_id: uuid.UUID,
    category_id: str,
    enabled: bool,
    config: NotificationsConfig,
) -> None:
    """Set a per-category email preference from the settings screen. Rejects an unknown category
    and refuses to switch off a locked (account-safety) one (D143)."""
    try:
        category = EmailCategory(category_id)
    except ValueError as exc:
        raise AppError("Unknown email category.", code="unknown_category") from exc
    if config.email.categories[category].locked and not enabled:
        raise AppError("This category can't be turned off.", code="category_locked")
    await set_email_preference(session, user_id, category, enabled)


async def unsubscribe(session: AsyncSession, token: str, config: NotificationsConfig) -> bool:
    """One-click unsubscribe from a signed token. Only ever turns a category off; a locked
    category or a bad token is a no-op. Returns whether a category was switched off."""
    parsed = parse_unsub_token(token)
    if parsed is None:
        return False
    user_id, category = parsed
    if config.email.categories[category].locked:
        return False
    await set_email_preference(session, user_id, category, False)
    return True


# --------------------------------------------------------------------------- enqueue


async def enqueue_for_notification(
    session: AsyncSession,
    notification_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: NotificationKind,
    config: NotificationsConfig,
    *,
    now: datetime | None = None,
) -> None:
    """Record intent to email for a freshly created in-app row, if the kind emails (D141). One
    row per (notification_id, email_category), so a handler re-run is harmless (D151)."""
    if not config.email.enabled:
        return
    category = config.email.kind_emails(kind)
    if category is None:
        return
    await session.execute(
        insert(NotificationDelivery)
        .values(
            user_id=user_id,
            notification_id=notification_id,
            kind=kind.value,
            email_category=category,
            status=EmailDeliveryStatus.PENDING,
            next_attempt_at=now or datetime.now(UTC),
        )
        .on_conflict_do_nothing(index_elements=["notification_id", "email_category"])
    )


async def enqueue_account_email(
    session: AsyncSession,
    user_id: uuid.UUID,
    kind: str,
    category: EmailCategory,
    *,
    now: datetime | None = None,
) -> None:
    """Record an account-safety email that has no in-app row (verification). No dedupe here: the
    event's processed-event record already makes the handler idempotent."""
    session.add(
        NotificationDelivery(
            user_id=user_id,
            notification_id=None,
            kind=kind,
            email_category=category,
            status=EmailDeliveryStatus.PENDING,
            next_attempt_at=now or datetime.now(UTC),
        )
    )


# --------------------------------------------------------------------------- unsubscribe tokens


def make_unsub_token(user_id: uuid.UUID, category: EmailCategory) -> str:
    """A stateless, signed one-click unsubscribe token: ``{user}:{category}:{sig}``."""
    sig = keyed_hash("email_unsub", str(user_id), category.value)
    return f"{user_id}:{category.value}:{sig}"


def parse_unsub_token(token: str) -> tuple[uuid.UUID, EmailCategory] | None:
    """Validate a one-click unsubscribe token; None if malformed or the signature is wrong."""
    parts = token.split(":")
    if len(parts) != 3:
        return None
    raw_user, raw_cat, sig = parts
    try:
        user_id = uuid.UUID(raw_user)
        category = EmailCategory(raw_cat)
    except ValueError:
        return None
    if not constant_time_equal(sig, keyed_hash("email_unsub", str(user_id), category.value)):
        return None
    return user_id, category


# --------------------------------------------------------------------------- rendering (templates)

_APP = "Good Deeds"


@dataclass(frozen=True)
class _Template:
    subject: str
    body: str  # plain-text paragraphs separated by blank lines; {app_link} is substituted


# Static copy, keyed by the delivery ``kind``. No member names or review details (D101/D150):
# the email is a nudge; the in-app notification carries the detail.
_TEMPLATES: dict[str, _Template] = {
    EMAIL_VERIFICATION_KIND: _Template(
        subject=f"Verify your email for {_APP}",
        body=(
            f"Welcome to {_APP}! Please confirm this email address by opening the link below.\n\n"
            "{verify_link}\n\n"
            "The link expires soon. If you didn't create an account, you can ignore this email."
        ),
    ),
    SIGNUP_EXISTS_KIND: _Template(
        subject=f"You already have a {_APP} account",
        body=(
            f"Someone just tried to create a {_APP} account with this email address, but you "
            "already have one.\n\n"
            "If this was you, simply sign in at {app_link} — or reset your password if you've "
            "forgotten it.\n\n"
            "If it wasn't you, no new account was created and you can safely ignore this email."
        ),
    ),
    NotificationKind.PASSWORD_CHANGED.value: _Template(
        subject=f"Your {_APP} password was changed",
        body=(
            f"Your {_APP} password was just changed. If this was you, no action is needed.\n\n"
            "If this wasn't you, please reset your password and contact support right away."
        ),
    ),
    NotificationKind.RECOGNISED.value: _Template(
        subject=f"You were recognised on {_APP}",
        body=("Someone recognised you for a good deed. \U0001f389\n\nOpen {app_link} to see it."),
    ),
    NotificationKind.TITLE_AWARDED.value: _Template(
        subject=f"You earned a title on {_APP}",
        body=(
            "Congratulations — you earned a Kindness Hero title for your good deeds!\n\n"
            "Open {app_link} to see your profile."
        ),
    ),
    NotificationKind.REVIEW_UPDATE.value: _Template(
        subject=f"An update for you in Reviews on {_APP}",
        body=(
            "There's an update for you in Reviews.\n\n"
            "Open {app_link} and go to Profile → Reviews to see it."
        ),
    ),
    NotificationKind.PHOTO_REMOVED.value: _Template(
        subject=f"An update about your content on {_APP}",
        body=(
            "A photo on one of your deeds was removed after review.\n\nOpen {app_link} for details."
        ),
    ),
    NotificationKind.COMMENT_REMOVED.value: _Template(
        subject=f"An update about your content on {_APP}",
        body=("One of your comments was removed after review.\n\nOpen {app_link} for details."),
    ),
    NotificationKind.AVATAR_REMOVED.value: _Template(
        subject=f"An update about your content on {_APP}",
        body=(
            "Your profile picture was removed because it didn't follow our photo guidelines.\n\n"
            "Open {app_link} for details."
        ),
    ),
}


def _html(paragraphs: str) -> str:
    body = "".join(f"<p>{line}</p>" for line in paragraphs.split("\n\n") if line.strip())
    return f"<!doctype html><html><body>{body}</body></html>"


async def render_email(
    session: AsyncSession,
    delivery: NotificationDelivery,
    recipient: identity.EmailRecipient,
    config: NotificationsConfig,
) -> OutgoingEmail | None:
    """Build the email from the delivery row and live ids. None means "nothing to send" (skip),
    e.g. a verification whose token can no longer be minted (already verified)."""
    template = _TEMPLATES.get(delivery.kind)
    if template is None:
        return None
    settings = get_settings()
    app_link = settings.web_base_url
    body = template.body
    headers: dict[str, str] = {}

    if delivery.kind == EMAIL_VERIFICATION_KIND:
        token = await identity.issue_email_verification(session, delivery.user_id)
        if token is None:
            return None
        verify_link = f"{app_link}/verify-email?token={token}"
        body = body.replace("{verify_link}", verify_link)

    body = body.replace("{app_link}", app_link)

    category = EmailCategory(delivery.email_category)
    if category not in EMAIL_TRANSACTIONAL:
        unsub = make_unsub_token(delivery.user_id, category)
        # RFC 8058 one-click: the List-Unsubscribe URL must accept POST server-side, so it is an
        # API endpoint (the web origin proxies /api to the backend), not an SPA route.
        unsub_url = f"{app_link}/api/notifications/email/unsubscribe?token={unsub}"
        headers["List-Unsubscribe"] = f"<{unsub_url}>"
        headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        body = f"{body}\n\nTo stop these emails, open: {unsub_url}"

    return OutgoingEmail(
        to=recipient.address,
        subject=template.subject,
        text_body=body,
        html_body=_html(body),
        headers=headers,
    )


# --------------------------------------------------------------------------- send job internals


async def _take_daily_email_slot(
    session: AsyncSession, user_id: uuid.UUID, now: datetime, config: NotificationsConfig
) -> bool:
    """Add one to the recipient's email count for the IST day if under the cap (D146)."""
    cap = config.email.daily_email_cap
    day = ist_day(now, config)
    stmt = (
        insert(NotificationDailyEmailCount)
        .values(user_id=user_id, day=day, count=1)
        .on_conflict_do_update(
            index_elements=["user_id", "day"],
            set_={"count": NotificationDailyEmailCount.count + 1},
            where=NotificationDailyEmailCount.count < cap,
        )
        .returning(NotificationDailyEmailCount.count)
    )
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def claim_one(session: AsyncSession, now: datetime) -> NotificationDelivery | None:
    """Lock and return the next due pending delivery (FOR UPDATE SKIP LOCKED), or None."""
    return await session.scalar(
        select(NotificationDelivery)
        .where(
            NotificationDelivery.status == EmailDeliveryStatus.PENDING,
            NotificationDelivery.next_attempt_at <= now,
        )
        .order_by(NotificationDelivery.next_attempt_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def _skip(delivery: NotificationDelivery, reason: str) -> None:
    delivery.status = EmailDeliveryStatus.SKIPPED
    delivery.failure_reason = reason[:255]


async def _maybe_suppress(
    session: AsyncSession, user_id: uuid.UUID, address: str, config: NotificationsConfig
) -> None:
    """Suppress the address after enough recent hard failures for this recipient (D145)."""
    threshold = config.email.hard_failure_suppress_threshold
    recent = await session.scalar(
        select(func.count())
        .select_from(NotificationDelivery)
        .where(
            NotificationDelivery.user_id == user_id,
            NotificationDelivery.status == EmailDeliveryStatus.FAILED,
            NotificationDelivery.created_at >= datetime.now(UTC) - timedelta(days=7),
        )
    )
    if (recent or 0) >= threshold:
        await suppress(
            session, address, EmailSuppressionReason.HARD_FAILURES, EmailSuppressionSource.JOB
        )


async def _record_failure(
    session: AsyncSession,
    delivery: NotificationDelivery,
    address: str,
    error: EmailSendError,
    config: NotificationsConfig,
    now: datetime,
) -> None:
    delivery.attempts += 1
    delivery.failure_reason = str(error)[:255]
    if error.permanent or delivery.attempts >= config.email.send_max_attempts:
        delivery.status = EmailDeliveryStatus.FAILED
        await _maybe_suppress(session, delivery.user_id, address, config)
    else:
        delivery.status = EmailDeliveryStatus.PENDING
        delivery.next_attempt_at = now + timedelta(seconds=config.email.backoff(delivery.attempts))


async def process(
    session: AsyncSession,
    provider: EmailProvider,
    delivery: NotificationDelivery,
    config: NotificationsConfig,
    now: datetime,
) -> None:
    """Apply eligibility, send, and record the result for one claimed delivery (D142/D144/D145)."""
    category = EmailCategory(delivery.email_category)
    transactional = category in EMAIL_TRANSACTIONAL

    recipient = await identity.email_recipient(session, delivery.user_id)
    if recipient is None or not recipient.active:
        return _skip(delivery, "no_address_or_inactive")
    if await is_suppressed(session, recipient.address):
        return _skip(delivery, "suppressed")
    if not transactional:
        if not await email_category_enabled(session, delivery.user_id, category, config):
            return _skip(delivery, "category_off")
        if not recipient.verified:
            return _skip(delivery, "unverified")
        if not await _take_daily_email_slot(session, delivery.user_id, now, config):
            return _skip(delivery, "daily_cap")

    email = await render_email(session, delivery, recipient, config)
    if email is None:
        return _skip(delivery, "nothing_to_send")

    try:
        message_id = await provider.send(email)
    except EmailSendError as exc:
        await _record_failure(session, delivery, recipient.address, exc, config, now)
        return

    delivery.status = EmailDeliveryStatus.SENT
    delivery.sent_at = now
    delivery.attempts += 1
    delivery.provider_message_id = message_id[:255]
