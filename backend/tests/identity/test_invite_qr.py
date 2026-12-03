"""M7B — the in-person invite QR (identity side): mint, resolve, single-use consume at sign-up."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import OutboxEvent
from app.modules.identity import _qr, service
from app.modules.identity.models import InviteConsumption, User
from tests.deeds.helpers import make_member

from .helpers import signup

pytestmark = pytest.mark.anyio

_QR_REFERRED = "identity.member_referred"


async def _invite_token(session: AsyncSession, inviter_user_id: uuid.UUID) -> str:
    user = await session.get(User, inviter_user_id)
    assert user is not None
    result = await service.invite_qr(session, user)
    assert result.scan_url.endswith(f"/invite/{result.token}")
    return result.token


async def _qr_referrals(session: AsyncSession) -> list[OutboxEvent]:
    rows = await session.scalars(select(OutboxEvent).where(OutboxEvent.event_type == _QR_REFERRED))
    return [e for e in rows if e.payload.get("source") == "qr"]


async def test_mint_and_resolve(session: AsyncSession) -> None:
    inviter = await make_member(session)
    token = await _invite_token(session, inviter.user_id)
    resolved = await service.resolve_invite_token(session, token)
    assert resolved is not None
    assert resolved[0] == inviter.user_id


async def test_resolve_rejects_garbage_and_deed_tokens(session: AsyncSession) -> None:
    inviter = await make_member(session)
    assert await service.resolve_invite_token(session, "not-a-token") is None
    assert await service.resolve_invite_token(session, None) is None
    # A deed-scan QR token (purpose "qr") must NOT resolve as an invite token (purpose separation).
    window = _qr.current_window(30)
    deed_token = _qr.make_token(inviter.short_id, inviter.key_version, window)  # default "qr"
    assert await service.resolve_invite_token(session, deed_token) is None


async def test_signup_with_invite_token_captures_qr_referral(
    session: AsyncSession, client: AsyncClient
) -> None:
    inviter = await make_member(session)
    token = await _invite_token(session, inviter.user_id)
    await signup(client, invite_token=token)

    events = await _qr_referrals(session)
    assert len(events) == 1
    assert events[0].payload["inviter_user_id"] == str(inviter.user_id)
    consumed = await session.scalar(
        select(func.count())
        .select_from(InviteConsumption)
        .where(InviteConsumption.inviter_user_id == inviter.user_id)
    )
    assert consumed == 1


async def test_replayed_token_consumed_once(session: AsyncSession, client: AsyncClient) -> None:
    inviter = await make_member(session)
    token = await _invite_token(session, inviter.user_id)
    # Two different strangers scan the same (screenshotted) token in the same window.
    await signup(client, invite_token=token)
    await signup(client, invite_token=token)

    # Only the first registration is linked; the replay is ignored (account still created).
    assert len(await _qr_referrals(session)) == 1
    consumed = await session.scalar(
        select(func.count())
        .select_from(InviteConsumption)
        .where(InviteConsumption.inviter_user_id == inviter.user_id)
    )
    assert consumed == 1


async def test_invite_preview_endpoint(session: AsyncSession, client: AsyncClient) -> None:
    inviter = await make_member(session)
    token = await _invite_token(session, inviter.user_id)
    ok = await client.get(f"/api/invite/{token}/preview")
    assert ok.status_code == 200
    assert ok.json()["handle"] == inviter.handle

    bad = await client.get("/api/invite/not-a-valid-token/preview")
    assert bad.status_code == 404
