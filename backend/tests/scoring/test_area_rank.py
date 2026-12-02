"""M6d area-vs-area rankings (docs/M6D-DESIGN.md §10): GET /api/leaderboards/areas.

Ledger-based, anonymous: areas are ranked by a fair log-scaled composite (never raw counts),
with a minimum-sample threshold, rank-change vs. the previous window, and no contributor
identities. Assertions use unique ward codes and relative checks so they hold regardless of any
other ledger rows in the database.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.deeds.helpers import Member, members
from tests.scoring.board_helpers import counted, ward

RECENT = datetime.now(UTC) - timedelta(days=2)
PREVIOUS = datetime.now(UTC) - timedelta(days=9)


async def _areas(client: AsyncClient, user: Member, qs: str = "period=all") -> dict[str, Any]:
    res = await client.get(f"/api/leaderboards/areas?{qs}", headers=user.headers)
    assert res.status_code == 200
    body: dict[str, Any] = res.json()
    return body


def _row(board: dict[str, Any], code: str) -> dict[str, Any] | None:
    return next((r for r in board["items"] if r["area_code"] == code), None)


async def test_ranks_qualifying_areas_and_excludes_below_threshold(
    session: AsyncSession, client: AsyncClient
) -> None:
    people = await members(session, 5)
    r, doers = people[0], people[1:]
    w1 = await ward(session, "ARANK1")
    w2 = await ward(session, "ARANK2")
    # w1: 3 distinct doers -> meets the default threshold (3 deeds, 2 contributors).
    for d in doers[:3]:
        await counted(session, d, r, region_id=w1, verified_at=RECENT)
    # w2: 1 deed -> below threshold.
    await counted(session, doers[0], r, region_id=w2, verified_at=RECENT)

    board = await _areas(client, r)
    w1_row = _row(board, "IN-KA-BLR-ARANK1")
    assert w1_row is not None
    assert w1_row["deeds"] == 3
    assert w1_row["contributors"] == 3
    assert _row(board, "IN-KA-BLR-ARANK2") is None  # below threshold, not ranked
    assert board["level"] == "ward"


async def test_more_active_area_ranks_higher(session: AsyncSession, client: AsyncClient) -> None:
    people = await members(session, 5)
    r, doers = people[0], people[1:]
    w_hi = await ward(session, "ARANKHI")
    w_lo = await ward(session, "ARANKLO")
    for d in doers:  # 4 distinct doers, 4 deeds
        await counted(session, d, r, region_id=w_hi, verified_at=RECENT)
    for d in doers[:3]:  # 3 distinct doers, 3 deeds
        await counted(session, d, r, region_id=w_lo, verified_at=RECENT)

    board = await _areas(client, r)
    hi = _row(board, "IN-KA-BLR-ARANKHI")
    lo = _row(board, "IN-KA-BLR-ARANKLO")
    assert hi is not None and lo is not None
    assert hi["score"] > lo["score"]
    assert hi["rank"] < lo["rank"]


async def test_rank_change_present_for_windows_absent_for_all_time(
    session: AsyncSession, client: AsyncClient
) -> None:
    people = await members(session, 4)
    r, doers = people[0], people[1:]
    w = await ward(session, "ARANKCH")
    # Qualify in both the current and the previous 7-day window.
    for d in doers:
        await counted(session, d, r, region_id=w, verified_at=RECENT)
        await counted(session, d, r, region_id=w, verified_at=PREVIOUS)

    windowed = _row(await _areas(client, r, "period=7"), "IN-KA-BLR-ARANKCH")
    assert windowed is not None
    assert isinstance(windowed["change"], int)  # ranked in the previous window too

    all_time = _row(await _areas(client, r, "period=all"), "IN-KA-BLR-ARANKCH")
    assert all_time is not None
    assert all_time["change"] is None  # no previous window for all-time


async def test_bad_params_and_auth_and_no_identity(
    session: AsyncSession, client: AsyncClient
) -> None:
    people = await members(session, 4)
    r, doers = people[0], people[1:]
    w = await ward(session, "ARANKPRIV")
    for d in doers:
        await counted(session, d, r, region_id=w, verified_at=RECENT)

    assert (await client.get("/api/leaderboards/areas")).status_code == 401
    bad_level = await client.get("/api/leaderboards/areas?level=galaxy", headers=r.headers)
    assert bad_level.status_code == 400
    bad_period = await client.get("/api/leaderboards/areas?period=999", headers=r.headers)
    assert bad_period.status_code == 400

    res = await client.get("/api/leaderboards/areas?period=all", headers=r.headers)
    text = res.text
    for forbidden in ("user_id", "handle", "doer", "reporter", "avatar", "contributor_id"):
        assert forbidden not in text, f"area rankings must not expose {forbidden!r}"
