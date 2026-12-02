"""M6d aggregates (docs/M6D-DESIGN.md §4, §6): per-ward counts of verified, publicly-listed
deeds driving the map's clusters/heatmap/stats.

Anonymous by construction: the endpoint composes feed visibility (listed deed ids) with a deeds
geometry aggregation and returns counts only. These tests pin per-area counting, the visibility
gate (hidden deeds excluded), the period window, the category filter and validation, auth, and
that no identity leaks. Assertions are delta-based so they hold regardless of any pre-existing
data in the database.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds.models import Area
from tests.deeds.helpers import Member, members
from tests.feed.helpers import set_post, verified_deed


async def _area_ids(session: AsyncSession, n: int) -> list[int]:
    return list(await session.scalars(select(Area.id).order_by(Area.id).limit(n)))


async def _agg(client: AsyncClient, user: Member, qs: str = "period=all") -> dict[str, Any]:
    res = await client.get(f"/api/geo/aggregates?{qs}", headers=user.headers)
    assert res.status_code == 200
    body: dict[str, Any] = res.json()
    return body


def _counts(body: dict[str, Any]) -> dict[int | None, int]:
    return {a["area_id"]: a["deed_count"] for a in body["areas"]}


async def test_counts_listed_verified_deeds_by_area(
    session: AsyncSession, client: AsyncClient
) -> None:
    doer, r1, r2, r3 = await members(session, 4)
    a1, a2 = await _area_ids(session, 2)
    before = _counts(await _agg(client, doer))

    for reporter in (r1, r2, r3):
        await verified_deed(session, reporter, doer, area_id=a1)
    await verified_deed(session, r1, doer, area_id=a2)

    after = _counts(await _agg(client, doer))
    assert after.get(a1, 0) - before.get(a1, 0) == 3
    assert after.get(a2, 0) - before.get(a2, 0) == 1


async def test_hidden_deeds_are_excluded(session: AsyncSession, client: AsyncClient) -> None:
    doer, r1 = await members(session, 2)
    [a1] = await _area_ids(session, 1)
    before = _counts(await _agg(client, doer)).get(a1, 0)

    await verified_deed(session, r1, doer, area_id=a1)
    hidden = await verified_deed(session, r1, doer, area_id=a1)
    await set_post(session, hidden, hidden_by_doer_at=datetime.now(UTC))

    after = _counts(await _agg(client, doer)).get(a1, 0)
    assert after - before == 1  # the hidden deed is not listed, so not counted


async def test_period_window_filters_by_verified_at(
    session: AsyncSession, client: AsyncClient
) -> None:
    doer, r1 = await members(session, 2)
    [a1] = await _area_ids(session, 1)
    now = datetime.now(UTC)
    base7 = _counts(await _agg(client, doer, "period=7")).get(a1, 0)
    base_all = _counts(await _agg(client, doer, "period=all")).get(a1, 0)

    await verified_deed(session, r1, doer, area_id=a1, verified_at=now - timedelta(days=100))
    await verified_deed(session, r1, doer, area_id=a1, verified_at=now - timedelta(days=2))

    assert _counts(await _agg(client, doer, "period=7")).get(a1, 0) - base7 == 1
    assert _counts(await _agg(client, doer, "period=all")).get(a1, 0) - base_all == 2


async def test_category_filter_and_validation(session: AsyncSession, client: AsyncClient) -> None:
    doer, r1 = await members(session, 2)
    [a1] = await _area_ids(session, 1)
    base = _counts(await _agg(client, doer, "period=all&category=animals")).get(a1, 0)

    await verified_deed(session, r1, doer, area_id=a1, category="animals")
    await verified_deed(session, r1, doer, area_id=a1, category="environment")

    after = _counts(await _agg(client, doer, "period=all&category=animals")).get(a1, 0)
    assert after - base == 1  # only the animals deed matches the filter
    assert (
        await client.get("/api/geo/aggregates?period=all&category=nope", headers=doer.headers)
    ).status_code == 400
    assert (
        await client.get("/api/geo/aggregates?period=999", headers=doer.headers)
    ).status_code == 400


async def test_aggregates_require_sign_in_and_leak_no_identity(
    session: AsyncSession, client: AsyncClient
) -> None:
    doer, r1 = await members(session, 2)
    [a1] = await _area_ids(session, 1)
    await verified_deed(session, r1, doer, area_id=a1)

    assert (await client.get("/api/geo/aggregates")).status_code == 401
    res = await client.get("/api/geo/aggregates?period=all", headers=doer.headers)
    text = res.text
    for forbidden in ("user_id", "handle", "deed_id", "doer", "reporter", "avatar"):
        assert forbidden not in text, f"aggregates must not expose {forbidden!r}"
