"""M7B — the invite-anomaly detector: an abnormal burst of in-person QR invites opens an
admin-review case (and nothing else)."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds._referral import store_referral
from app.modules.deeds.models import ReferralSource
from app.modules.deeds.service import ReferralAwaitingConfirmation
from app.modules.fraud.handlers import flag_invite_anomaly
from app.modules.fraud.models import FlagCaseType
from tests.deeds.helpers import Member, make_member

from .helpers import cases_for, publish_fraud

pytestmark = pytest.mark.anyio


async def _burst(session: AsyncSession, inviter: Member, n: int) -> Member:
    last = inviter
    for _ in range(n):
        last = await make_member(session)
        await store_referral(session, inviter.user_id, last.user_id, ReferralSource.QR)
    return last


async def _trigger(session: AsyncSession, inviter: Member, invitee: Member) -> None:
    await flag_invite_anomaly(
        session,
        ReferralAwaitingConfirmation(
            referral_id=uuid.uuid4(),
            inviter_user_id=inviter.user_id,
            invitee_user_id=invitee.user_id,
        ),
    )


async def test_burst_opens_a_case(session: AsyncSession) -> None:
    await publish_fraud(
        session,
        invite_anomaly={"qr_max_per_inviter": 2},
        detectors_enabled={"invite_anomaly": True},
    )
    inviter = await make_member(session)
    last = await _burst(session, inviter, 3)
    await _trigger(session, inviter, last)
    cases = await cases_for(session, FlagCaseType.INVITE_ANOMALY, inviter)
    assert len(cases) == 1


async def test_under_threshold_is_quiet(session: AsyncSession) -> None:
    await publish_fraud(
        session,
        invite_anomaly={"qr_max_per_inviter": 5},
        detectors_enabled={"invite_anomaly": True},
    )
    inviter = await make_member(session)
    last = await _burst(session, inviter, 2)
    await _trigger(session, inviter, last)
    assert await cases_for(session, FlagCaseType.INVITE_ANOMALY, inviter) == []


async def test_disabled_detector_is_quiet(session: AsyncSession) -> None:
    await publish_fraud(
        session,
        invite_anomaly={"qr_max_per_inviter": 1},
        detectors_enabled={"invite_anomaly": False},
    )
    inviter = await make_member(session)
    last = await _burst(session, inviter, 3)
    await _trigger(session, inviter, last)
    assert await cases_for(session, FlagCaseType.INVITE_ANOMALY, inviter) == []
