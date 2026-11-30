"""Event handlers of the showcase module (docs/M6C-DESIGN.md §6, D127, D135).

Each re-checks the affected member's live shares in the handler's transaction: a withdrawn
award or an inactive account switches shares off (the image move follows within seconds through
``showcase.hold_revoked``), and anything that lowers a share or changes the profile picture asks
for a re-render. No notifications are sent (§6).

From scoring it hears only ``AwardWithdrawn``, the member-safe twin of ``HeroTitleRevoked`` and
``BadgeRevoked`` (no case data, D104/D112). Identity has no account-status event yet (suspensions
are set directly): a suspended or blocked owner's pages are neutral at view time without being
switched off, and come back when the account is active again (SEC6C-L4). ``UserAnonymised``
(account deletion) switches every share off and scrubs the card text at once (SEC6C-L3).
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import subscribe
from app.modules.deeds.service import DeedCountsForPointsChanged, DeedRejected, DeedWithdrawn
from app.modules.identity.service import UserAnonymised
from app.modules.media.service import AvatarChanged
from app.modules.scoring.service import AwardWithdrawn
from app.modules.showcase import _shares
from app.modules.showcase._limits import load_showcase


def _now() -> datetime:
    return datetime.now(UTC)


@subscribe(AwardWithdrawn)
async def on_award_withdrawn(session: AsyncSession, event: AwardWithdrawn) -> None:
    _, config = await load_showcase(session)
    await _shares.recheck_user(session, event.user_id, config, _now())


@subscribe(AvatarChanged)
async def on_avatar_changed(session: AsyncSession, event: AvatarChanged) -> None:
    """A new, removed or restored picture: re-render the shares that show it (a removed one
    falls back to initials). S7 serves the neutral image until then."""
    await _shares.request_render(session, event.user_id, _now(), avatar_only=True)


@subscribe(UserAnonymised)
async def on_user_anonymised(session: AsyncSession, event: UserAnonymised) -> None:
    await _shares.anonymise(session, event.user_id, _now())


async def _doer_changed(session: AsyncSession, doer_id: uuid.UUID | None) -> None:
    """A deed stopped counting for its doer: their deed count may have fallen."""
    if doer_id is None:
        return
    _, config = await load_showcase(session)
    await _shares.recheck_user(session, doer_id, config, _now())


@subscribe(DeedWithdrawn)
async def on_deed_withdrawn(session: AsyncSession, event: DeedWithdrawn) -> None:
    await _doer_changed(session, event.doer_id)


@subscribe(DeedRejected)
async def on_deed_rejected(session: AsyncSession, event: DeedRejected) -> None:
    await _doer_changed(session, event.doer_id)


@subscribe(DeedCountsForPointsChanged)
async def on_counts_for_points_changed(
    session: AsyncSession, event: DeedCountsForPointsChanged
) -> None:
    await _doer_changed(session, event.doer_id)
