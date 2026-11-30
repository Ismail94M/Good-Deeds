"""Helpers for showcase tests (typed, so mypy strict covers them)."""

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import DomainEvent, emit, handlers_for, run_handler
from app.core.runtime_config import publish
from app.core.storage import MemoryStorage
from app.modules.scoring._limits import load_leaderboard
from app.modules.scoring.models import HeroTitle, LeaderboardSnapshot, TitleLevel, UserBadge
from app.modules.showcase import _images, _shares
from app.modules.showcase._limits import ShowcaseConfig, load_showcase
from app.modules.showcase.models import ShowcaseShare
from tests.deeds.helpers import Member
from tests.feed.helpers import verified_deed
from tests.scoring.board_helpers import city, ward

SHOWCASE = "app.modules.showcase."
CODE_IN_PAGE = re.compile(r"/s/([A-Za-z0-9_-]+)")


async def publish_showcase(session: AsyncSession, **changes: Any) -> ShowcaseConfig:
    _, current = await load_showcase(session)
    new = ShowcaseConfig.model_validate({**current.model_dump(mode="json"), **changes})
    await publish(session, new, actor_id=None, reason="test")
    await session.flush()
    return new


async def give_badge(session: AsyncSession, member: Member, slug: str = "kind_5") -> uuid.UUID:
    version, _ = await load_leaderboard(session)
    badge = UserBadge(
        id=uuid.uuid4(), user_id=member.user_id, badge_slug=slug, config_version=version
    )
    session.add(badge)
    await session.flush()
    return badge.id


_codes = iter(range(1, 10_000))


async def give_title(
    session: AsyncSession,
    member: Member,
    *,
    key: str = "hero",
    month: date = date(2026, 10, 1),
    place: int = 1,
    level: TitleLevel = TitleLevel.WARD,
) -> uuid.UUID:
    """A final-month Area (or City) title, with the final snapshot it comes from."""
    version, _ = await load_leaderboard(session)
    if level == TitleLevel.CITY:
        region = await city(session)
    else:
        region = await ward(session, f"SC{next(_codes)}")
    snapshot = LeaderboardSnapshot(
        id=uuid.uuid4(),
        region_id=region,
        period_month=month,
        config_version=version,
        final=True,
        entry_count=1,
    )
    session.add(snapshot)
    await session.flush()
    title = HeroTitle(
        id=uuid.uuid4(),
        period_month=month,
        region_id=region,
        level_kind=level,
        place=place,
        title_key=key,
        user_id=member.user_id,
        snapshot_id=snapshot.id,
        config_version=version,
    )
    session.add(title)
    await session.flush()
    return title.id


async def verified_deeds(
    session: AsyncSession, doer: Member, reporter: Member, n: int
) -> list[uuid.UUID]:
    return [await verified_deed(session, reporter, doer, publish=False) for _ in range(n)]


async def run_showcase(session: AsyncSession, event: DomainEvent) -> int:
    """Emit ``event`` and run the showcase handlers for it, as the worker would."""
    row = emit(session, event)
    await session.flush()
    ran = 0
    for name in handlers_for(event.event_type):
        if name.startswith(SHOWCASE) and await run_handler(session, row.id, name):
            ran += 1
    return ran


async def share_row(session: AsyncSession, share_id: uuid.UUID | str) -> ShowcaseShare:
    share = await session.scalar(
        select(ShowcaseShare)
        .where(ShowcaseShare.id == uuid.UUID(str(share_id)))
        .execution_options(populate_existing=True)
    )
    assert share is not None
    return share


async def render(session: AsyncSession, storage: MemoryStorage) -> int:
    _, config = await load_showcase(session)
    return await _shares.render_due(session, storage, config, datetime.now(UTC), 50)


async def hold(session: AsyncSession, storage: MemoryStorage) -> int:
    return await _images.hold_pending(session, storage, datetime.now(UTC))


async def create(
    client: AsyncClient, member: Member, items: list[dict[str, Any]], **flags: Any
) -> dict[str, Any]:
    body = {"items": items, "consent": True, **flags}
    resp = await client.post("/api/showcase/shares", json=body, headers=member.headers)
    assert resp.status_code == 201, resp.text
    data: dict[str, Any] = resp.json()
    return data


def days_ago(days: float) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)
