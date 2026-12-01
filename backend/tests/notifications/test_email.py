"""M6B email delivery: eligibility, the send job's per-delivery processing, retries and
suppression, one-click unsubscribe, per-category preferences, and the SES/SNS webhook.

The send path is exercised through ``_email.process`` with a fake provider, so no real SMTP is
touched; the console provider is never relied on for assertions (its state is global)."""

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.email import EmailSendError, OutgoingEmail
from app.core.errors import AppError
from app.modules.identity.models import User
from app.modules.notifications import _email, _sns
from app.modules.notifications._limits import NotificationsConfig, load_notifications
from app.modules.notifications.models import (
    SIGNUP_EXISTS_KIND,
    EmailCategory,
    EmailDeliveryStatus,
    EmailSuppressionReason,
    EmailSuppressionSource,
    NotificationDelivery,
    NotificationKind,
)
from tests.deeds.helpers import Member, members
from tests.notifications.helpers import publish_notifications, send


class FakeProvider:
    """Records sends, or raises a chosen error to drive the retry/suppression paths."""

    def __init__(self, error: EmailSendError | None = None) -> None:
        self.error = error
        self.sent: list[OutgoingEmail] = []

    async def send(self, email: OutgoingEmail) -> str:
        if self.error is not None:
            raise self.error
        self.sent.append(email)
        return "fake-message-id"


async def set_email(session: AsyncSession, member: Member, email: str, *, verified: bool) -> None:
    user = await session.get(User, member.user_id)
    assert user is not None
    user.email = email
    user.email_verified_at = datetime.now(UTC) if verified else None
    await session.flush()


async def deliveries_for(session: AsyncSession, member: Member) -> list[NotificationDelivery]:
    rows = await session.scalars(
        select(NotificationDelivery)
        .where(NotificationDelivery.user_id == member.user_id)
        .order_by(NotificationDelivery.created_at)
        .execution_options(populate_existing=True)
    )
    return list(rows)


async def _config(session: AsyncSession) -> NotificationsConfig:
    _, config = await load_notifications(session)
    return config


# --------------------------------------------------------------------- enqueue eligibility


async def test_email_eligible_kind_enqueues_a_delivery(session: AsyncSession) -> None:
    (recipient, actor) = await members(session, 2)
    await send(session, NotificationKind.RECOGNISED, recipient, actor=actor)
    rows = await deliveries_for(session, recipient)
    assert len(rows) == 1
    assert rows[0].email_category == EmailCategory.RECOGNITION
    assert rows[0].status == EmailDeliveryStatus.PENDING


async def test_non_email_kind_enqueues_nothing(session: AsyncSession) -> None:
    (recipient,) = await members(session, 1)
    # PHOTO_KEPT is in-app only (not in EMAIL_KIND_CATEGORY).
    await send(session, NotificationKind.PHOTO_KEPT, recipient)
    assert await deliveries_for(session, recipient) == []


async def test_enqueue_is_one_per_group(session: AsyncSession) -> None:
    (recipient, actor) = await members(session, 2)
    await send(session, NotificationKind.RECOGNISED, recipient, actor=actor)
    rows = await deliveries_for(session, recipient)
    assert len(rows) == 1
    nid = rows[0].notification_id
    assert nid is not None
    # Simulate the handler re-running for the same notification row.
    config = await _config(session)
    await _email.enqueue_for_notification(
        session, nid, recipient.user_id, NotificationKind.RECOGNISED, config
    )
    again = await session.scalars(
        select(NotificationDelivery).where(NotificationDelivery.notification_id == nid)
    )
    assert len(list(again)) == 1


# --------------------------------------------------------------------- send-time eligibility


async def _one_delivery(
    session: AsyncSession, recipient: Member, actor: Member
) -> NotificationDelivery:
    await send(session, NotificationKind.RECOGNISED, recipient, actor=actor)
    return (await deliveries_for(session, recipient))[0]


async def test_verified_recipient_is_sent(session: AsyncSession) -> None:
    recipient, actor = await members(session, 2)
    await set_email(session, recipient, "v@example.com", verified=True)
    delivery = await _one_delivery(session, recipient, actor)
    provider = FakeProvider()
    await _email.process(session, provider, delivery, await _config(session), datetime.now(UTC))
    assert delivery.status == EmailDeliveryStatus.SENT
    assert delivery.sent_at is not None
    assert len(provider.sent) == 1
    assert "List-Unsubscribe" in provider.sent[0].headers


async def test_unverified_recipient_non_transactional_is_skipped(session: AsyncSession) -> None:
    recipient, actor = await members(session, 2)
    await set_email(session, recipient, "u@example.com", verified=False)
    delivery = await _one_delivery(session, recipient, actor)
    provider = FakeProvider()
    await _email.process(session, provider, delivery, await _config(session), datetime.now(UTC))
    assert delivery.status == EmailDeliveryStatus.SKIPPED
    assert delivery.failure_reason == "unverified"
    assert provider.sent == []


async def test_signup_exists_email_renders_and_sends(session: AsyncSession) -> None:
    # PT-003: the "you already have an account" email to an existing owner (account-safety).
    (recipient,) = await members(session, 1)
    await set_email(session, recipient, "owner@example.com", verified=False)
    await _email.enqueue_account_email(
        session, recipient.user_id, SIGNUP_EXISTS_KIND, EmailCategory.ACCOUNT_SAFETY
    )
    delivery = (await deliveries_for(session, recipient))[0]
    provider = FakeProvider()
    await _email.process(session, provider, delivery, await _config(session), datetime.now(UTC))
    assert delivery.status == EmailDeliveryStatus.SENT
    assert "already have" in provider.sent[0].text_body.lower()
    assert "List-Unsubscribe" not in provider.sent[0].headers  # transactional


async def test_account_safety_sends_even_when_unverified(session: AsyncSession) -> None:
    (recipient,) = await members(session, 1)
    await set_email(session, recipient, "pw@example.com", verified=False)
    await send(session, NotificationKind.PASSWORD_CHANGED, recipient)
    delivery = (await deliveries_for(session, recipient))[0]
    provider = FakeProvider()
    await _email.process(session, provider, delivery, await _config(session), datetime.now(UTC))
    assert delivery.status == EmailDeliveryStatus.SENT
    # Transactional mail carries no unsubscribe.
    assert "List-Unsubscribe" not in provider.sent[0].headers


async def test_suppressed_address_is_skipped(session: AsyncSession) -> None:
    (recipient,) = await members(session, 1)
    await set_email(session, recipient, "sup@example.com", verified=True)
    await _email.suppress(
        session, "sup@example.com", EmailSuppressionReason.BOUNCE, EmailSuppressionSource.SES_SNS
    )
    await send(session, NotificationKind.PASSWORD_CHANGED, recipient)
    delivery = (await deliveries_for(session, recipient))[0]
    await _email.process(
        session, FakeProvider(), delivery, await _config(session), datetime.now(UTC)
    )
    assert delivery.status == EmailDeliveryStatus.SKIPPED
    assert delivery.failure_reason == "suppressed"


async def test_category_off_skips(session: AsyncSession) -> None:
    recipient, actor = await members(session, 2)
    await set_email(session, recipient, "c@example.com", verified=True)
    await _email.set_email_preference(session, recipient.user_id, EmailCategory.RECOGNITION, False)
    delivery = await _one_delivery(session, recipient, actor)
    await _email.process(
        session, FakeProvider(), delivery, await _config(session), datetime.now(UTC)
    )
    assert delivery.failure_reason == "category_off"


async def test_daily_cap_enforced(session: AsyncSession) -> None:
    config = await publish_notifications(session, email={"daily_email_cap": 2})
    recipient, actor = await members(session, 2)
    await set_email(session, recipient, "cap@example.com", verified=True)
    sent = 0
    for _ in range(4):
        await send(session, NotificationKind.RECOGNISED, recipient, actor=actor)
        delivery = (await deliveries_for(session, recipient))[-1]
        await _email.process(session, FakeProvider(), delivery, config, datetime.now(UTC))
        if delivery.status == EmailDeliveryStatus.SENT:
            sent += 1
    assert sent == 2


# --------------------------------------------------------------------- retries & suppression


async def test_transient_failure_retries_with_backoff(session: AsyncSession) -> None:
    recipient, actor = await members(session, 2)
    await set_email(session, recipient, "t@example.com", verified=True)
    delivery = await _one_delivery(session, recipient, actor)
    now = datetime.now(UTC)
    await _email.process(
        session,
        FakeProvider(EmailSendError("down", permanent=False)),
        delivery,
        await _config(session),
        now,
    )
    assert delivery.status == EmailDeliveryStatus.PENDING
    assert delivery.attempts == 1
    assert delivery.next_attempt_at is not None and delivery.next_attempt_at > now


async def test_permanent_failure_fails_and_suppresses_after_threshold(
    session: AsyncSession,
) -> None:
    config = await publish_notifications(session, email={"hard_failure_suppress_threshold": 1})
    recipient, actor = await members(session, 2)
    await set_email(session, recipient, "perm@example.com", verified=True)
    delivery = await _one_delivery(session, recipient, actor)
    await _email.process(
        session,
        FakeProvider(EmailSendError("bad", permanent=True)),
        delivery,
        config,
        datetime.now(UTC),
    )
    assert delivery.status == EmailDeliveryStatus.FAILED
    assert await _email.is_suppressed(session, "perm@example.com")


# --------------------------------------------------------------------- unsubscribe & prefs


async def test_unsubscribe_token_round_trip(session: AsyncSession) -> None:
    (recipient,) = await members(session, 1)
    config = await _config(session)
    token = _email.make_unsub_token(recipient.user_id, EmailCategory.RECOGNITION)
    assert await _email.unsubscribe(session, token, config) is True
    assert (
        await _email.email_category_enabled(
            session, recipient.user_id, EmailCategory.RECOGNITION, config
        )
        is False
    )


async def test_unsubscribe_rejects_locked_and_bad_tokens(session: AsyncSession) -> None:
    (recipient,) = await members(session, 1)
    config = await _config(session)
    locked = _email.make_unsub_token(recipient.user_id, EmailCategory.ACCOUNT_SAFETY)
    assert await _email.unsubscribe(session, locked, config) is False
    assert await _email.unsubscribe(session, "nonsense", config) is False
    assert _email.parse_unsub_token("a:b") is None
    tampered = _email.make_unsub_token(recipient.user_id, EmailCategory.RECOGNITION)[:-1] + "x"
    assert _email.parse_unsub_token(tampered) is None


async def test_update_preference_refuses_locked(session: AsyncSession) -> None:
    (recipient,) = await members(session, 1)
    config = await _config(session)
    with pytest.raises(AppError):
        await _email.update_email_preference(
            session, recipient.user_id, "account_safety", False, config
        )


async def test_one_click_unsubscribe_endpoint(session: AsyncSession, client: AsyncClient) -> None:
    (recipient,) = await members(session, 1)
    await session.commit()
    token = _email.make_unsub_token(recipient.user_id, EmailCategory.RECOGNITION)
    resp = await client.post(f"/api/notifications/email/unsubscribe?token={token}")
    assert resp.status_code == 200
    assert resp.json()["unsubscribed"] is True
    config = await _config(session)
    assert (
        await _email.email_category_enabled(
            session, recipient.user_id, EmailCategory.RECOGNITION, config
        )
        is False
    )


# --------------------------------------------------------------------- SES/SNS webhook

ARN = "arn:aws:sns:ap-south-1:123456789012:gooddeeds-ses"


def _settings() -> Settings:
    return Settings(_env_file=None, env="development", cookie_secure=False, ses_sns_topic_arn=ARN)


async def test_sns_wrong_topic_ignored_before_signature(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: dict[str, bool] = {"verify": False}

    async def _verify(_message: dict[str, Any]) -> bool:
        called["verify"] = True
        return True

    monkeypatch.setattr(_sns, "verify_signature", _verify)
    result = await _sns.handle_message(
        session, _settings(), {"TopicArn": "other", "Type": "Notification"}
    )
    assert result == "ignored_topic"
    assert called["verify"] is False


async def test_sns_bad_signature_does_nothing(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _verify(_message: dict[str, Any]) -> bool:
        return False

    monkeypatch.setattr(_sns, "verify_signature", _verify)
    result = await _sns.handle_message(
        session, _settings(), {"TopicArn": ARN, "Type": "Notification", "Message": "{}"}
    )
    assert result == "bad_signature"


async def test_sns_permanent_bounce_suppresses(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _verify(_message: dict[str, Any]) -> bool:
        return True

    monkeypatch.setattr(_sns, "verify_signature", _verify)
    message = json.dumps(
        {
            "notificationType": "Bounce",
            "bounce": {
                "bounceType": "Permanent",
                "bouncedRecipients": [{"emailAddress": "bounce@example.com"}],
            },
        }
    )
    result = await _sns.handle_message(
        session, _settings(), {"TopicArn": ARN, "Type": "Notification", "Message": message}
    )
    assert result == "suppressed_1"
    assert await _email.is_suppressed(session, "bounce@example.com")


async def test_sns_transient_bounce_not_suppressed(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _verify(_message: dict[str, Any]) -> bool:
        return True

    monkeypatch.setattr(_sns, "verify_signature", _verify)
    message = json.dumps(
        {
            "notificationType": "Bounce",
            "bounce": {
                "bounceType": "Transient",
                "bouncedRecipients": [{"emailAddress": "t@example.com"}],
            },
        }
    )
    result = await _sns.handle_message(
        session, _settings(), {"TopicArn": ARN, "Type": "Notification", "Message": message}
    )
    assert result == "suppressed_0"
    assert await _email.is_suppressed(session, "t@example.com") is False


def test_sns_ssrf_host_guard() -> None:
    assert _sns._aws_https("https://sns.ap-south-1.amazonaws.com/x.pem") is True
    assert _sns._aws_https("http://sns.ap-south-1.amazonaws.com/x.pem") is False
    assert _sns._aws_https("https://evil.com/x.pem") is False
    assert _sns._aws_https("https://sns.ap-south-1.amazonaws.com.evil.com/x") is False
