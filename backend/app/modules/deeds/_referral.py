"""Referral as a Verified Deed (M7A, docs/M7A-DESIGN.md).

When an invitee — someone who signed up with an inviter's handle as ``ref`` — completes their first
independently-verified deed, the inviter earns one Verified Deed: a real ``deeds`` row (doer = the
inviter, reporter = the "Good Deeds" system account, method ``referral``, no location, verified and
counted). It flows through the normal scoring path, so it counts toward the inviter's total,
points, impact, leaderboards and Kindness Hero (D-M7A-1), but it is kept out of the public feed and
map (feed skips ``referral`` deeds). If the qualifying deed is later invalidated, the credit
reverses and the referral returns to ``pending`` so a genuine later deed can re-credit (O3).

Safeguards: self-referral is impossible (``MemberReferred`` is never emitted when ref resolves to
the invitee, and one phone → one account ever); each invitee credits once (``referrals`` unique);
the qualifying deed's reporter must not be the inviter (independence); credit is withheld when the
inviter and invitee share a device; and a monthly cap can keep excess credits out of prize rank.
"""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound
from app.core.events import emit
from app.modules.deeds._common import ist_day, ist_month, utcnow
from app.modules.deeds._limits import ReferralConfig, load_limits, load_referral
from app.modules.deeds.events import DeedVerified, DeedWithdrawn, ReferralAwaitingConfirmation
from app.modules.deeds.models import (
    Deed,
    DeedStatus,
    Referral,
    ReferralSource,
    ReferralStatus,
    SameActGroup,
    VerificationMethod,
)
from app.modules.identity import service as identity

_ACTIVE = (ReferralStatus.AWAITING_CONFIRMATION, ReferralStatus.CONFIRMED)
_ACTIVE_SQL = "status IN ('awaiting_confirmation', 'confirmed')"

REFERRAL_DESCRIPTION = (
    "Invited a new member to Good Deeds, who joined the community and completed their first "
    "independently verified good deed."
)


async def store_referral(
    session: AsyncSession,
    inviter_id: uuid.UUID,
    invitee_id: uuid.UUID,
    source: ReferralSource = ReferralSource.LINK,
) -> None:
    """Record an inviter→invitee referral from ``MemberReferred``. A link referral (M7A) is active
    (``confirmed``) at once; a QR referral (M7B) is ``awaiting_confirmation`` with a 7-day expiry
    and prompts the inviter. Idempotent: at most one *active* referral per invitee (a
    declined/expired one can be replaced)."""
    now = utcnow()
    if source == ReferralSource.QR:
        _, config = await load_referral(session)
        status = ReferralStatus.AWAITING_CONFIRMATION
        expires_at = now + timedelta(days=config.confirm_expiry_days)
        confirmed_at = None
    else:
        status = ReferralStatus.CONFIRMED
        expires_at = None
        confirmed_at = now
    result = await session.execute(
        pg_insert(Referral)
        .values(
            inviter_user_id=inviter_id,
            invitee_user_id=invitee_id,
            source=source,
            status=status,
            expires_at=expires_at,
            confirmed_at=confirmed_at,
        )
        .on_conflict_do_nothing(index_elements=["invitee_user_id"], index_where=text(_ACTIVE_SQL))
        .returning(Referral.id)
    )
    referral_id = result.scalar_one_or_none()
    if referral_id is not None and source == ReferralSource.QR:
        emit(
            session,
            ReferralAwaitingConfirmation(
                referral_id=referral_id,
                inviter_user_id=inviter_id,
                invitee_user_id=invitee_id,
            ),
        )


async def credit_for_first_deed(session: AsyncSession, deed_id: uuid.UUID) -> None:
    """On the invitee's first independently-verified counted deed, award the inviter one Verified
    Deed. A no-op unless the doer has a pending referral and every safeguard passes."""
    deed = await session.get(Deed, deed_id)
    # Recursion guard: never react to our own referral credit deeds.
    if deed is None or deed.verification_method == VerificationMethod.REFERRAL:
        return
    if deed.status != DeedStatus.VERIFIED or not deed.counts_for_points:
        return
    invitee_id = deed.doer_user_id
    if invitee_id is None:
        return

    # Credit only a CONFIRMED referral (M7B: QR referrals must be inviter-confirmed first; link
    # referrals are confirmed on creation) that has not already been credited.
    referral = await session.scalar(
        select(Referral)
        .where(
            Referral.invitee_user_id == invitee_id,
            Referral.status == ReferralStatus.CONFIRMED,
            Referral.credit_deed_id.is_(None),
        )
        .with_for_update()
    )
    if referral is None:
        return

    _, config = await load_referral(session)
    if not config.enabled:
        return
    inviter_id = referral.inviter_user_id

    # T3 — independence: the inviter must not be the witness of the invitee's deed. Leave the
    # referral pending so a later, genuinely independent deed can still earn it.
    if config.require_independent_reporter and deed.reporter_user_id == inviter_id:
        return
    # T5 — shared-device ring: withhold credit when inviter and invitee share a device.
    if config.block_credit_on_shared_device:
        shared = await identity.device_hashes(session, inviter_id) & await identity.device_hashes(
            session, invitee_id
        )
        if shared:
            return

    now = utcnow()
    prize_rank = await _within_prize_cap(session, inviter_id, config, now)
    credit = await _create_credit_deed(session, inviter_id, prize_rank=prize_rank, now=now)
    # Credit is tracked by the deed id, independent of the confirmation status (stays CONFIRMED).
    referral.qualifying_deed_id = deed_id
    referral.credit_deed_id = credit.id
    referral.credited_at = now
    await session.flush()


async def reverse_for_invalidated_deed(session: AsyncSession, deed_id: uuid.UUID) -> None:
    """When an invitee's qualifying deed is withdrawn/rejected, withdraw the inviter's referral
    credit deed (scoring reverses the points/prize rank) and return the referral to pending."""
    referral = await session.scalar(
        select(Referral)
        .where(
            Referral.qualifying_deed_id == deed_id,
            Referral.credit_deed_id.is_not(None),
        )
        .with_for_update()
    )
    if referral is None or referral.credit_deed_id is None:
        return
    credit = await session.get(Deed, referral.credit_deed_id, with_for_update=True)
    if credit is not None and credit.status == DeedStatus.VERIFIED:
        now = utcnow()
        credit.status = DeedStatus.WITHDRAWN
        credit.withdrawn_at = now
        emit(
            session,
            DeedWithdrawn(
                deed_id=credit.id,
                reporter_id=credit.reporter_user_id,
                doer_id=credit.doer_user_id,
                previous_status="verified",
                same_act_group_id=credit.same_act_group_id,
            ),
        )
    # Clear the credit; the referral stays CONFIRMED so a genuine later deed can re-credit (O3).
    referral.qualifying_deed_id = None
    referral.credit_deed_id = None
    referral.credited_at = None
    await session.flush()


async def confirm_referral(
    session: AsyncSession,
    referral_id: uuid.UUID,
    inviter_id: uuid.UUID,
    *,
    recognition_kind: str | None = None,
    recognition_note: str | None = None,
) -> Referral:
    """M7B: the inviter confirms an awaiting QR referral, optionally leaving a recognition note (a
    note only — never a deed). Atomic + idempotent: a second confirm is a no-op; a
    declined/expired referral cannot be confirmed."""
    referral = await session.scalar(
        select(Referral).where(Referral.id == referral_id).with_for_update()
    )
    if referral is None or referral.inviter_user_id != inviter_id:
        raise NotFound("No such invitation.", code="referral_not_found")
    if referral.status == ReferralStatus.CONFIRMED:
        return referral  # idempotent
    if referral.status != ReferralStatus.AWAITING_CONFIRMATION:
        raise Conflict("This invitation can no longer be confirmed.", code="referral_not_awaiting")
    _, config = await load_referral(session)
    # A recognition note never creates or verifies a deed and awards no points (D-M7B-5).
    kind = recognition_kind if recognition_kind in config.recognition_kinds else None
    referral.status = ReferralStatus.CONFIRMED
    referral.confirmed_at = utcnow()
    referral.recognition_kind = kind
    referral.recognition_note = (recognition_note or "").strip() or None
    await session.flush()
    return referral


async def decline_referral(
    session: AsyncSession, referral_id: uuid.UUID, inviter_id: uuid.UUID
) -> Referral:
    """M7B: the inviter declines an awaiting QR referral — no credit, ever. Atomic + idempotent."""
    referral = await session.scalar(
        select(Referral).where(Referral.id == referral_id).with_for_update()
    )
    if referral is None or referral.inviter_user_id != inviter_id:
        raise NotFound("No such invitation.", code="referral_not_found")
    if referral.status == ReferralStatus.DECLINED:
        return referral  # idempotent
    if referral.status != ReferralStatus.AWAITING_CONFIRMATION:
        raise Conflict("This invitation can no longer be declined.", code="referral_not_awaiting")
    referral.status = ReferralStatus.DECLINED
    referral.declined_at = utcnow()
    await session.flush()
    return referral


async def expire_awaiting_referrals(session: AsyncSession, now: datetime | None = None) -> int:
    """M7B job: expire awaiting QR referrals past their window (no credit). Returns the count."""
    now = now or utcnow()
    result = await session.execute(
        update(Referral)
        .where(
            Referral.status == ReferralStatus.AWAITING_CONFIRMATION,
            Referral.expires_at.is_not(None),
            Referral.expires_at < now,
        )
        .values(status=ReferralStatus.EXPIRED)
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def awaiting_referrals_for(
    session: AsyncSession, inviter_id: uuid.UUID
) -> list[tuple[uuid.UUID, uuid.UUID, datetime]]:
    """M7B: the inviter's awaiting QR referrals (referral_id, invitee_id, created_at), newest
    first — for the 'pending invitations' surface. Identity-free; the caller resolves names."""
    rows = await session.execute(
        select(Referral.id, Referral.invitee_user_id, Referral.created_at)
        .where(
            Referral.inviter_user_id == inviter_id,
            Referral.status == ReferralStatus.AWAITING_CONFIRMATION,
        )
        .order_by(Referral.created_at.desc())
    )
    return [(r.id, r.invitee_user_id, r.created_at) for r in rows]


async def recent_qr_invite_count(
    session: AsyncSession, inviter_id: uuid.UUID, since: datetime
) -> int:
    """M7B: how many in-person (QR) referrals this inviter created since ``since`` — the signal for
    the invite-anomaly fraud detector. Counts QR referrals in any confirmation state."""
    count = await session.scalar(
        select(func.count())
        .select_from(Referral)
        .where(
            Referral.inviter_user_id == inviter_id,
            Referral.source == ReferralSource.QR,
            Referral.created_at >= since,
        )
    )
    return int(count or 0)


async def _within_prize_cap(
    session: AsyncSession, inviter_id: uuid.UUID, config: ReferralConfig, now: datetime
) -> bool:
    """Whether this new referral credit is within the inviter's monthly prize-rank cap (T6). 0 =
    no cap. Excess credits still count for the Verified Deeds total, just not prize rank."""
    if config.prize_rank_monthly_cap <= 0:
        return True
    start, end = ist_month(now)
    count = await session.scalar(
        select(func.count())
        .select_from(Referral)
        .where(
            Referral.inviter_user_id == inviter_id,
            Referral.credit_deed_id.is_not(None),
            Referral.credited_at >= start,
            Referral.credited_at < end,
        )
    )
    return int(count or 0) < config.prize_rank_monthly_cap


async def _create_credit_deed(
    session: AsyncSession, inviter_id: uuid.UUID, *, prize_rank: bool, now: datetime
) -> Deed:
    limits_version, limits = await load_limits(session)
    _, rconfig = await load_referral(session)
    system_id = await identity.system_user_id(session)

    # Each referral deed is its own singleton group (counts_for_points needs a group; referral
    # deeds never group with real acts).
    group = SameActGroup(
        doer_user_id=inviter_id,
        centre=None,
        anchor_at=now,
        radius_m=limits.same_act_radius_m,
        window_minutes=limits.same_act_window_minutes,
        cap=limits.same_act_cap,
        verified_count=1,
        counted_count=1,
        distinct_reporters=1,
        limits_version=limits_version,
    )
    session.add(group)
    await session.flush()

    deed = Deed(
        reporter_user_id=system_id,
        doer_user_id=inviter_id,
        category=rconfig.credit_category,
        description=REFERRAL_DESCRIPTION,
        beneficiaries_count=None,
        location=None,
        occurred_at=now,
        reported_at=now,
        report_day=ist_day(now),
        status=DeedStatus.VERIFIED,
        verification_method=VerificationMethod.REFERRAL,
        verified_at=now,
        scan_id=None,
        same_act_group_id=group.id,
        counts_for_points=True,
        prize_rank_eligible=prize_rank,
        limits_version=limits_version,
        area_id=None,
    )
    session.add(deed)
    await session.flush()
    emit(
        session,
        DeedVerified(
            deed_id=deed.id,
            reporter_id=system_id,
            doer_id=inviter_id,
            method="referral",
            verified_at=now,
            same_act_group_id=group.id,
            counts_for_points=True,
            prize_rank_eligible=prize_rank,
            limits_version=limits_version,
        ),
    )
    return deed
