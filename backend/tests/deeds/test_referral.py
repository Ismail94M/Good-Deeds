"""M7A — referral as a Verified Deed (docs/M7A-DESIGN.md).

An inviter earns one fully prize-eligible Verified Deed when their invitee completes a first
independently-verified deed: credited once, private to the inviter (never in the feed), reversed if
the qualifying deed is invalidated, and protected by the independence + shared-device safeguards.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.runtime_config import load, publish
from app.modules.deeds import service as deeds
from app.modules.deeds._common import ist_day
from app.modules.deeds._limits import ReferralConfig
from app.modules.deeds._referral import (
    credit_for_first_deed,
    reverse_for_invalidated_deed,
    store_referral,
)
from app.modules.deeds.models import (
    Deed,
    DeedStatus,
    Referral,
    ReferralStatus,
    SameActGroup,
    VerificationMethod,
)
from app.modules.feed._projection import sync_post
from app.modules.identity import service as identity
from app.modules.identity.models import UserDevice
from app.modules.scoring._ledger import reconcile_deed
from app.modules.scoring.models import LedgerRole, PointsLedger

from .helpers import make_member

pytestmark = pytest.mark.anyio


async def _verified_deed(
    session: AsyncSession,
    doer_id: uuid.UUID,
    reporter_id: uuid.UUID,
    *,
    counts: bool = True,
    now: datetime | None = None,
) -> Deed:
    """A plain verified, counted deed by ``doer``, witnessed by ``reporter`` (invite path, so no
    scan/location needed) — stands in for the invitee's first real deed."""
    now = now or datetime.now(UTC)
    group = SameActGroup(
        doer_user_id=doer_id,
        centre=None,
        anchor_at=now,
        radius_m=200,
        window_minutes=120,
        cap=5,
        verified_count=1,
        counted_count=1,
        distinct_reporters=1,
        limits_version=1,
    )
    session.add(group)
    await session.flush()
    deed = Deed(
        reporter_user_id=reporter_id,
        doer_user_id=doer_id,
        category="community",
        description="Helped a neighbour carry their groceries home.",
        occurred_at=now,
        reported_at=now,
        report_day=ist_day(now),
        status=DeedStatus.VERIFIED,
        verification_method=VerificationMethod.INVITE_ACCEPT,
        verified_at=now,
        same_act_group_id=group.id,
        counts_for_points=counts,
        prize_rank_eligible=True,
        limits_version=1,
    )
    session.add(deed)
    await session.flush()
    return deed


async def _credit_deed(session: AsyncSession, inviter_id: uuid.UUID) -> Deed | None:
    return await session.scalar(
        select(Deed).where(
            Deed.doer_user_id == inviter_id,
            Deed.verification_method == VerificationMethod.REFERRAL,
        )
    )


async def test_credit_on_first_independent_deed(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    witness = await make_member(session)
    await store_referral(session, inviter.user_id, invitee.user_id)

    deed = await _verified_deed(session, invitee.user_id, witness.user_id)
    await credit_for_first_deed(session, deed.id)

    credit = await _credit_deed(session, inviter.user_id)
    assert credit is not None
    assert credit.status == DeedStatus.VERIFIED
    assert credit.counts_for_points and credit.prize_rank_eligible
    assert credit.location is None and credit.scan_id is None
    system_id = await identity.system_user_id(session)
    assert credit.reporter_user_id == system_id
    # Folds into the inviter's Verified Deeds count.
    assert await deeds.verified_deed_count(session, inviter.user_id) == 1

    referral = await session.scalar(
        select(Referral).where(Referral.invitee_user_id == invitee.user_id)
    )
    assert referral is not None
    assert referral.status == ReferralStatus.CONFIRMED
    assert referral.qualifying_deed_id == deed.id
    assert referral.credit_deed_id == credit.id

    # Fully prize-eligible via the normal scoring path, with no system-reporter noise.
    await reconcile_deed(session, credit.id)
    doer_row = await session.scalar(
        select(PointsLedger).where(
            PointsLedger.deed_id == credit.id, PointsLedger.role == LedgerRole.DOER
        )
    )
    assert doer_row is not None
    assert doer_row.points > 0 and doer_row.deed_units == 1
    assert doer_row.counts_for_prize_rank is True
    assert doer_row.counterpart_user_id is None  # out of concentration / tie-break
    reporter_rows = await session.scalar(
        select(func.count())
        .select_from(PointsLedger)
        .where(PointsLedger.deed_id == credit.id, PointsLedger.role == LedgerRole.REPORTER)
    )
    assert reporter_rows == 0  # the system account earns nothing


async def test_credited_only_once_per_invitee(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    witness1 = await make_member(session)
    witness2 = await make_member(session)
    await store_referral(session, inviter.user_id, invitee.user_id)

    first = await _verified_deed(session, invitee.user_id, witness1.user_id)
    await credit_for_first_deed(session, first.id)
    second = await _verified_deed(session, invitee.user_id, witness2.user_id)
    await credit_for_first_deed(session, second.id)

    credits = await session.scalar(
        select(func.count())
        .select_from(Deed)
        .where(
            Deed.doer_user_id == inviter.user_id,
            Deed.verification_method == VerificationMethod.REFERRAL,
        )
    )
    assert credits == 1


async def test_no_credit_when_inviter_is_the_witness(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    await store_referral(session, inviter.user_id, invitee.user_id)

    # The inviter witnessing their own invitee's first deed must not earn credit (independence).
    deed = await _verified_deed(session, invitee.user_id, inviter.user_id)
    await credit_for_first_deed(session, deed.id)

    assert await _credit_deed(session, inviter.user_id) is None
    referral = await session.scalar(
        select(Referral).where(Referral.invitee_user_id == invitee.user_id)
    )
    assert referral is not None and referral.status == ReferralStatus.CONFIRMED


async def test_no_credit_without_a_referral(session: AsyncSession) -> None:
    doer = await make_member(session)
    witness = await make_member(session)
    deed = await _verified_deed(session, doer.user_id, witness.user_id)
    await credit_for_first_deed(session, deed.id)
    assert await _credit_deed(session, doer.user_id) is None


async def test_shared_device_withholds_credit(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    witness = await make_member(session)
    await store_referral(session, inviter.user_id, invitee.user_id)
    shared = "device-hash-shared"
    session.add_all(
        [
            UserDevice(user_id=inviter.user_id, device_hash=shared),
            UserDevice(user_id=invitee.user_id, device_hash=shared),
        ]
    )
    await session.flush()

    deed = await _verified_deed(session, invitee.user_id, witness.user_id)
    await credit_for_first_deed(session, deed.id)
    assert await _credit_deed(session, inviter.user_id) is None


async def test_reversal_returns_referral_to_pending(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    witness = await make_member(session)
    await store_referral(session, inviter.user_id, invitee.user_id)
    deed = await _verified_deed(session, invitee.user_id, witness.user_id)
    await credit_for_first_deed(session, deed.id)
    credit = await _credit_deed(session, inviter.user_id)
    assert credit is not None
    await reconcile_deed(session, credit.id)

    # The invitee's qualifying deed is invalidated → reverse the inviter's credit.
    deed.status = DeedStatus.WITHDRAWN
    deed.withdrawn_at = datetime.now(UTC)
    await session.flush()
    await reverse_for_invalidated_deed(session, deed.id)

    await session.refresh(credit)
    assert credit.status == DeedStatus.WITHDRAWN
    referral = await session.scalar(
        select(Referral).where(Referral.invitee_user_id == invitee.user_id)
    )
    assert (
        referral is not None
        and referral.status == ReferralStatus.CONFIRMED
        and referral.credit_deed_id is None
    )
    assert referral.credit_deed_id is None

    await reconcile_deed(session, credit.id)
    net_units = await session.scalar(
        select(func.coalesce(func.sum(PointsLedger.deed_units), 0)).where(
            PointsLedger.deed_id == credit.id, PointsLedger.role == LedgerRole.DOER
        )
    )
    assert net_units == 0  # award reversed, drops from boards


async def test_referral_deed_is_never_in_the_feed(session: AsyncSession) -> None:
    inviter = await make_member(session)
    invitee = await make_member(session)
    witness = await make_member(session)
    await store_referral(session, inviter.user_id, invitee.user_id)
    deed = await _verified_deed(session, invitee.user_id, witness.user_id)
    await credit_for_first_deed(session, deed.id)
    credit = await _credit_deed(session, inviter.user_id)
    assert credit is not None
    assert await sync_post(session, credit.id) is None


async def test_disabled_config_skips_credit(session: AsyncSession) -> None:
    _, config = await load(session, ReferralConfig)
    await publish(
        session,
        ReferralConfig(**{**config.model_dump(), "enabled": False}),
        actor_id=None,
        reason="test off",
    )
    inviter = await make_member(session)
    invitee = await make_member(session)
    witness = await make_member(session)
    await store_referral(session, inviter.user_id, invitee.user_id)
    deed = await _verified_deed(session, invitee.user_id, witness.user_id)
    await credit_for_first_deed(session, deed.id)
    assert await _credit_deed(session, inviter.user_id) is None


async def test_store_referral_is_once_per_invitee(session: AsyncSession) -> None:
    a = await make_member(session)
    b = await make_member(session)
    invitee = await make_member(session)
    await store_referral(session, a.user_id, invitee.user_id)
    await store_referral(session, b.user_id, invitee.user_id)  # ignored (unique invitee)
    rows = await session.scalar(
        select(func.count())
        .select_from(Referral)
        .where(Referral.invitee_user_id == invitee.user_id)
    )
    assert rows == 1
    referral = await session.scalar(
        select(Referral).where(Referral.invitee_user_id == invitee.user_id)
    )
    assert referral is not None and referral.inviter_user_id == a.user_id
