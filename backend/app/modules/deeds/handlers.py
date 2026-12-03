"""Deeds event handlers (docs/M5-DESIGN.md D89, §5; M7A referral credit, docs/M7A-DESIGN.md).

``FlagDecisionFinal``: the fraud decision on these deeds is final for everyone on them (the
appeal window closed or the appeals were upheld, D100), so each is rejected through
``_reject.reject_for_fraud``. That skips a deed that is no longer verified (withdrawn, or
already rejected by a redelivered event), so the handler is idempotent. ``deeds`` imports only
this event from fraud (D78, ``tests/test_architecture.py``).

M7A referral credit: ``MemberReferred`` (from identity) records the inviter→invitee link;
``DeedVerified`` on the invitee's first independent deed earns the inviter a referral Verified Deed
(the credit deed is itself ``referral``-method and is skipped, so there is no recursion);
``DeedWithdrawn``/``DeedRejected`` on a qualifying deed reverse the credit. All handlers are
idempotent.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import subscribe
from app.modules.deeds._referral import (
    credit_for_first_deed,
    reverse_for_invalidated_deed,
    store_referral,
)
from app.modules.deeds._reject import reject_for_fraud
from app.modules.deeds.events import DeedRejected, DeedVerified, DeedWithdrawn
from app.modules.deeds.models import ReferralSource
from app.modules.fraud.service import FlagDecisionFinal
from app.modules.identity.service import MemberReferred


@subscribe(FlagDecisionFinal)
async def reject_fraud_deeds(session: AsyncSession, event: FlagDecisionFinal) -> None:
    for deed_id in sorted(event.rejected_deed_ids):
        await reject_for_fraud(session, deed_id, event.case_id, event.actor_id)


@subscribe(MemberReferred)
async def record_referral(session: AsyncSession, event: MemberReferred) -> None:
    await store_referral(
        session, event.inviter_user_id, event.invitee_user_id, ReferralSource(event.source)
    )


@subscribe(DeedVerified)
async def credit_referrer(session: AsyncSession, event: DeedVerified) -> None:
    await credit_for_first_deed(session, event.deed_id)


@subscribe(DeedWithdrawn)
async def reverse_referral_on_withdraw(session: AsyncSession, event: DeedWithdrawn) -> None:
    await reverse_for_invalidated_deed(session, event.deed_id)


@subscribe(DeedRejected)
async def reverse_referral_on_reject(session: AsyncSession, event: DeedRejected) -> None:
    await reverse_for_invalidated_deed(session, event.deed_id)
