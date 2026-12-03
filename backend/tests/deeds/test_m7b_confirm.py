"""M7B — inviter confirmation of in-person (QR) referrals: awaiting → confirmed/declined/expired,
credit gated on confirmation, idempotency, re-invite."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound
from app.modules.deeds import _referral
from app.modules.deeds.models import Referral, ReferralSource, ReferralStatus

from .helpers import make_member
from .test_referral import _credit_deed, _verified_deed

pytestmark = pytest.mark.anyio


async def _qr_referral(
    session: AsyncSession, inviter_id: uuid.UUID, invitee_id: uuid.UUID
) -> Referral:
    await _referral.store_referral(session, inviter_id, invitee_id, ReferralSource.QR)
    referral = await session.scalar(select(Referral).where(Referral.invitee_user_id == invitee_id))
    assert referral is not None
    return referral


async def test_qr_referral_is_awaiting_confirmation(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    referral = await _qr_referral(session, inviter.user_id, invitee.user_id)
    assert referral.status == ReferralStatus.AWAITING_CONFIRMATION
    assert referral.source == ReferralSource.QR
    assert referral.expires_at is not None


async def test_credit_blocked_until_confirmed(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    w1 = await make_member(session)
    w2 = await make_member(session)
    referral = await _qr_referral(session, inviter.user_id, invitee.user_id)

    # Awaiting: the invitee's first deed must NOT earn the inviter credit yet.
    deed1 = await _verified_deed(session, invitee.user_id, w1.user_id)
    await _referral.credit_for_first_deed(session, deed1.id)
    assert await _credit_deed(session, inviter.user_id) is None

    # Confirm, then a later genuine deed earns the credit.
    await _referral.confirm_referral(session, referral.id, inviter.user_id)
    await session.refresh(referral)
    assert referral.status == ReferralStatus.CONFIRMED
    deed2 = await _verified_deed(session, invitee.user_id, w2.user_id)
    await _referral.credit_for_first_deed(session, deed2.id)
    assert await _credit_deed(session, inviter.user_id) is not None


async def test_confirm_with_recognition_note(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    referral = await _qr_referral(session, inviter.user_id, invitee.user_id)
    await _referral.confirm_referral(
        session,
        referral.id,
        inviter.user_id,
        recognition_kind="helped_someone",
        recognition_note="Carried my shopping up the stairs.",
    )
    await session.refresh(referral)
    assert referral.recognition_kind == "helped_someone"
    assert referral.recognition_note == "Carried my shopping up the stairs."
    # An unknown dropdown value is ignored (never trusted).
    other = await make_member(session)
    r2 = await _qr_referral(session, inviter.user_id, other.user_id)
    await _referral.confirm_referral(session, r2.id, inviter.user_id, recognition_kind="evil")
    await session.refresh(r2)
    assert r2.recognition_kind is None


async def test_confirm_is_idempotent_and_authorised(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    stranger = await make_member(session)
    referral = await _qr_referral(session, inviter.user_id, invitee.user_id)

    await _referral.confirm_referral(session, referral.id, inviter.user_id)
    # Second confirm is a no-op, not an error.
    again = await _referral.confirm_referral(session, referral.id, inviter.user_id)
    assert again.status == ReferralStatus.CONFIRMED
    # Someone else cannot confirm it.
    with pytest.raises(NotFound):
        await _referral.confirm_referral(session, referral.id, stranger.user_id)


async def test_decline_blocks_and_cannot_be_confirmed(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    witness = await make_member(session)
    referral = await _qr_referral(session, inviter.user_id, invitee.user_id)

    await _referral.decline_referral(session, referral.id, inviter.user_id)
    await session.refresh(referral)
    assert referral.status == ReferralStatus.DECLINED
    # No credit after decline.
    deed = await _verified_deed(session, invitee.user_id, witness.user_id)
    await _referral.credit_for_first_deed(session, deed.id)
    assert await _credit_deed(session, inviter.user_id) is None
    # A declined referral can't be confirmed.
    with pytest.raises(Conflict):
        await _referral.confirm_referral(session, referral.id, inviter.user_id)


async def test_expiry_sweep(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    referral = await _qr_referral(session, inviter.user_id, invitee.user_id)
    referral.expires_at = datetime.now(UTC) - timedelta(days=1)
    await session.flush()
    expired = await _referral.expire_awaiting_referrals(session)
    assert expired >= 1
    await session.refresh(referral)
    assert referral.status == ReferralStatus.EXPIRED


async def test_reinvite_after_decline(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    referral = await _qr_referral(session, inviter.user_id, invitee.user_id)
    await _referral.decline_referral(session, referral.id, inviter.user_id)
    # The invitee can be invited again (the partial unique only blocks an active referral).
    await _referral.store_referral(session, inviter.user_id, invitee.user_id, ReferralSource.QR)
    active = await session.scalars(
        select(Referral).where(
            Referral.invitee_user_id == invitee.user_id,
            Referral.status == ReferralStatus.AWAITING_CONFIRMATION,
        )
    )
    assert len(list(active)) == 1
