"""M6B email verification: the service (issue / verify / resend) and the HTTP endpoints."""

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import OutboxEvent
from app.modules.identity import service as identity
from app.modules.identity.events import EmailVerificationRequested
from app.modules.identity.models import EmailVerification, User
from tests.deeds.helpers import Member, members
from tests.identity.helpers import signup


async def _with_email(session: AsyncSession, verified: bool) -> Member:
    (member,) = await members(session, 1)
    user = await session.get(User, member.user_id)
    assert user is not None
    user.email = f"{member.handle}@example.com"
    user.email_verified_at = datetime.now(UTC) if verified else None
    await session.flush()
    return member


async def test_issue_then_verify_marks_verified(session: AsyncSession) -> None:
    member = await _with_email(session, verified=False)
    token = await identity.issue_email_verification(session, member.user_id)
    assert token is not None
    assert await identity.verify_email(session, token) is True
    recipient = await identity.email_recipient(session, member.user_id)
    assert recipient is not None and recipient.verified is True


async def test_token_is_single_use(session: AsyncSession) -> None:
    member = await _with_email(session, verified=False)
    token = await identity.issue_email_verification(session, member.user_id)
    assert token is not None
    assert await identity.verify_email(session, token) is True
    assert await identity.verify_email(session, token) is False


async def test_expired_token_rejected(session: AsyncSession) -> None:
    member = await _with_email(session, verified=False)
    token = await identity.issue_email_verification(session, member.user_id)
    assert token is not None
    await session.execute(
        update(EmailVerification)
        .where(EmailVerification.user_id == member.user_id)
        .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
    )
    assert await identity.verify_email(session, token) is False


async def test_issue_is_noop_when_already_verified(session: AsyncSession) -> None:
    member = await _with_email(session, verified=True)
    assert await identity.issue_email_verification(session, member.user_id) is None
    assert await identity.request_email_verification(session, member.user_id) is False


async def test_newest_token_supersedes_older(session: AsyncSession) -> None:
    member = await _with_email(session, verified=False)
    old = await identity.issue_email_verification(session, member.user_id)
    new = await identity.issue_email_verification(session, member.user_id)
    assert old is not None and new is not None and old != new
    assert await identity.verify_email(session, old) is False
    assert await identity.verify_email(session, new) is True


async def test_bad_and_empty_tokens_rejected(session: AsyncSession) -> None:
    assert await identity.verify_email(session, "") is False
    assert await identity.verify_email(session, "not-a-real-token") is False


async def test_password_signup_requests_verification(
    session: AsyncSession, client: AsyncClient
) -> None:
    await signup(client)
    events = await session.scalars(
        select(OutboxEvent).where(OutboxEvent.event_type == EmailVerificationRequested.event_type)
    )
    assert len(list(events)) == 1


async def test_verify_endpoint(session: AsyncSession, client: AsyncClient) -> None:
    member = await _with_email(session, verified=False)
    token = await identity.issue_email_verification(session, member.user_id)
    await session.commit()
    resp = await client.post("/api/auth/email/verify", json={"token": token})
    assert resp.status_code == 200
    assert resp.json()["verified"] is True
    bad = await client.post("/api/auth/email/verify", json={"token": "garbage"})
    assert bad.status_code == 200
    assert bad.json()["verified"] is False


async def test_resend_endpoint_is_neutral(client: AsyncClient) -> None:
    s = await signup(client)
    resp = await client.post("/api/users/me/email/verify/resend", headers=s.headers)
    assert resp.status_code == 200
    assert resp.json()["requested"] is True
