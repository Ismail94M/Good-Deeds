"""M7B — the inviter's "someone joined through your QR" in-app prompt."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds.service import DeedVerified, ReferralAwaitingConfirmation
from app.modules.notifications import handlers
from app.modules.notifications.models import NotificationKind
from tests.deeds.helpers import members

from .helpers import rows_for

pytestmark = pytest.mark.anyio


async def test_invite_awaiting_notifies_the_inviter(session: AsyncSession) -> None:
    inviter, invitee = await members(session, 2)
    referral_id = uuid.uuid4()
    await handlers.on_referral_awaiting(
        session,
        ReferralAwaitingConfirmation(
            referral_id=referral_id,
            inviter_user_id=inviter.user_id,
            invitee_user_id=invitee.user_id,
        ),
    )
    rows = await rows_for(session, inviter)
    assert len(rows) == 1
    row = rows[0]
    assert row.kind == NotificationKind.INVITE_CONFIRM
    assert invitee.user_id in row.actor_ids
    assert row.data["referral_id"] == str(referral_id)
    # The invitee is not notified.
    assert await rows_for(session, invitee) == []


async def test_referral_credit_deed_notifies_nobody(session: AsyncSession) -> None:
    inviter, system = await members(session, 2)
    # A referral credit deed (method="referral") must never produce a "recognised" notification.
    await handlers.on_deed_verified(
        session,
        DeedVerified(
            deed_id=uuid.uuid4(),
            reporter_id=system.user_id,
            doer_id=inviter.user_id,
            method="referral",
            verified_at=datetime.now(UTC),
            same_act_group_id=uuid.uuid4(),
            counts_for_points=True,
            prize_rank_eligible=True,
            limits_version=1,
        ),
    )
    assert await rows_for(session, inviter) == []
