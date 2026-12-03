"""M7A — referral capture at sign-up (docs/M7A-DESIGN.md)."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import OutboxEvent
from app.modules.identity.models import User

from .helpers import register_only, signup

pytestmark = pytest.mark.anyio

_REFERRED = "identity.member_referred"


async def _referred(session: AsyncSession) -> list[OutboxEvent]:
    return list(
        await session.scalars(select(OutboxEvent).where(OutboxEvent.event_type == _REFERRED))
    )


async def test_signup_with_ref_emits_member_referred(
    session: AsyncSession, client: AsyncClient
) -> None:
    await register_only(client, handle="inviterbob")
    inviter_id = await session.scalar(select(User.id).where(User.handle == "inviterbob"))
    await register_only(client, ref="inviterbob")

    events = await _referred(session)
    assert len(events) == 1
    assert events[0].payload["inviter_user_id"] == str(inviter_id)


async def test_signup_without_ref_emits_nothing(session: AsyncSession, client: AsyncClient) -> None:
    await register_only(client)
    assert await _referred(session) == []


async def test_unknown_ref_is_ignored(session: AsyncSession, client: AsyncClient) -> None:
    await register_only(client, ref="nobody-here")
    assert await _referred(session) == []


async def test_referral_preview(session: AsyncSession, client: AsyncClient) -> None:
    await register_only(client, handle="inviteralice")
    ok = await client.get("/api/referrals/preview", params={"ref": "inviteralice"})
    assert ok.status_code == 200
    assert ok.json()["handle"] == "inviteralice"

    missing = await client.get("/api/referrals/preview", params={"ref": "ghost-handle"})
    assert missing.status_code == 404


async def test_my_referral_link(session: AsyncSession, client: AsyncClient) -> None:
    me = await signup(client, handle="linkowner")
    res = await client.get(
        "/api/users/me/referral", headers={"Authorization": f"Bearer {me.access}"}
    )
    assert res.status_code == 200
    body = res.json()
    assert body["code"] == "linkowner"
    assert body["url"].endswith("/join?ref=linkowner")
