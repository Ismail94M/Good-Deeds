"""M6d statistics (docs/M6D-DESIGN.md §5): GET /api/geo/stats.

Aggregate stats over verified, publicly-listed deeds — total, active areas, most-active areas,
category distribution and change vs. the previous equal-length period. Anonymous (counts only).
Assertions are delta-based so they hold regardless of pre-existing data.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds.models import Area
from tests.deeds.helpers import Member, members
from tests.feed.helpers import verified_deed


async def _area_ids(session: AsyncSession, n: int) -> list[int]:
    return list(await session.scalars(select(Area.id).order_by(Area.id).limit(n)))


async def _stats(client: AsyncClient, user: Member, period: str = "all") -> dict[str, Any]:
    res = await client.get(f"/api/geo/stats?period={period}", headers=user.headers)
    assert res.status_code == 200
    body: dict[str, Any] = res.json()
    return body


def _cat(stats: dict[str, Any], slug: str) -> int:
    return next((c["deed_count"] for c in stats["by_category"] if c["category"] == slug), 0)


async def test_totals_and_category_distribution(session: AsyncSession, client: AsyncClient) -> None:
    doer, r = await members(session, 2)
    a1, a2 = await _area_ids(session, 2)
    before = await _stats(client, doer)

    for _i in range(3):
        await verified_deed(session, r, doer, area_id=a1, category="animals")
    for _i in range(2):
        await verified_deed(session, r, doer, area_id=a2, category="environment")

    after = await _stats(client, doer)
    assert after["total"] - before["total"] == 5
    assert _cat(after, "animals") - _cat(before, "animals") == 3
    assert _cat(after, "environment") - _cat(before, "environment") == 2
    # most_active is ordered by count descending.
    counts = [a["deed_count"] for a in after["most_active"]]
    assert counts == sorted(counts, reverse=True)
    assert len(after["most_active"]) <= 5


async def test_change_over_time_present_for_windows_absent_for_all_time(
    session: AsyncSession, client: AsyncClient
) -> None:
    doer, r = await members(session, 2)
    [a1] = await _area_ids(session, 1)
    now = datetime.now(UTC)
    await verified_deed(session, r, doer, area_id=a1, verified_at=now - timedelta(days=1))
    await verified_deed(session, r, doer, area_id=a1, verified_at=now - timedelta(days=9))

    windowed = await _stats(client, doer, "7")
    assert isinstance(windowed["previous_total"], int)
    assert isinstance(windowed["change"], int)

    all_time = await _stats(client, doer, "all")
    assert all_time["previous_total"] is None
    assert all_time["change"] is None


async def test_stats_require_sign_in_and_leak_no_identity(
    session: AsyncSession, client: AsyncClient
) -> None:
    doer, r = await members(session, 2)
    [a1] = await _area_ids(session, 1)
    await verified_deed(session, r, doer, area_id=a1)

    assert (await client.get("/api/geo/stats")).status_code == 401
    res = await client.get("/api/geo/stats?period=all", headers=doer.headers)
    text = res.text
    for forbidden in ("user_id", "handle", "deed_id", "doer", "reporter", "avatar"):
        assert forbidden not in text, f"stats must not expose {forbidden!r}"
