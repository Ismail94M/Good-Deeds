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
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import emit
from app.modules.deeds._common import ist_day, ist_month, utcnow
from app.modules.deeds._limits import ReferralConfig, load_limits, load_referral
from app.modules.deeds.events import DeedVerified, DeedWithdrawn
from app.modules.deeds.models import (
    Deed,
    DeedStatus,
    Referral,
    ReferralStatus,
    SameActGroup,
    VerificationMethod,
)
from app.modules.identity import service as identity

REFERRAL_DESCRIPTION = (
    "Invited a new member to Good Deeds, who joined the community and completed their first "
    "independently verified good deed."
)


async def store_referral(
    session: AsyncSession, inviter_id: uuid.UUID, invitee_id: uuid.UUID
) -> None:
    """Record a pending inviter→invitee referral (from ``MemberReferred``). Idempotent on the
    invitee (one referral per invited person)."""
    await session.execute(
        pg_insert(Referral)
        .values(
            inviter_user_id=inviter_id,
            invitee_user_id=invitee_id,
            status=ReferralStatus.PENDING,
        )
        .on_conflict_do_nothing(index_elements=["invitee_user_id"])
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

    referral = await session.scalar(
        select(Referral)
        .where(
            Referral.invitee_user_id == invitee_id,
            Referral.status == ReferralStatus.PENDING,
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
    referral.status = ReferralStatus.CREDITED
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
            Referral.status == ReferralStatus.CREDITED,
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
    referral.status = ReferralStatus.PENDING
    referral.qualifying_deed_id = None
    referral.credit_deed_id = None
    referral.credited_at = None
    await session.flush()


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
            Referral.status == ReferralStatus.CREDITED,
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
