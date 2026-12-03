"""Public Bangalore impact endpoint (docs/SEO-DESIGN.md §3): aggregate totals only, verified
counted deeds only, IST monthly boundaries, and no personal data in the response."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds.models import Area, DeedStatus, VerificationMethod
from app.modules.deeds.service import ist_month
from tests.deeds.helpers import make_member
from tests.feed.helpers import verified_deed

pytestmark = pytest.mark.anyio

PATH = "/api/public/impact/bangalore"


async def _area_ids(session: AsyncSession, n: int) -> list[int]:
    return list(await session.scalars(select(Area.id).order_by(Area.id).limit(n)))


def _now() -> datetime:
    return datetime.now(UTC)


async def test_empty_month_returns_a_valid_zero_state(client: AsyncClient) -> None:
    res = await client.get(PATH)
    assert res.status_code == 200
    body = res.json()
    assert body["city"] == "Bangalore"
    assert body["verified_deeds"] == 0
    assert body["people_helped"] == 0
    assert body["active_areas"] == 0
    assert body["month_label"]


async def test_counts_only_verified_counted_deeds(
    client: AsyncClient, session: AsyncSession
) -> None:
    reporter, doer = await make_member(session), await make_member(session)
    a1, a2 = await _area_ids(session, 2)
    await verified_deed(session, reporter, doer, area_id=a1, beneficiaries_count=3)
    await verified_deed(session, reporter, doer, area_id=a2, beneficiaries_count=1)

    body = (await client.get(PATH)).json()
    assert body["verified_deeds"] == 2
    assert body["people_helped"] == 4  # 3 + 1
    assert body["active_areas"] == 2


async def test_unspecified_beneficiaries_count_as_one(
    client: AsyncClient, session: AsyncSession
) -> None:
    reporter, doer = await make_member(session), await make_member(session)
    [a1] = await _area_ids(session, 1)
    await verified_deed(session, reporter, doer, area_id=a1, beneficiaries_count=None)
    await verified_deed(session, reporter, doer, area_id=a1, beneficiaries_count=5)

    body = (await client.get(PATH)).json()
    assert body["verified_deeds"] == 2
    assert body["people_helped"] == 6  # 1 (null->1) + 5


def _status_overrides(status: DeedStatus) -> dict[str, Any]:
    """Field combinations each non-verified status needs to satisfy the deeds check constraints."""
    if status is DeedStatus.PENDING:
        return {
            "status": status,
            "verification_method": VerificationMethod.INVITE_ACCEPT,
            "doer_user_id": None,
            "verified_at": None,
            "same_act_group_id": None,
            "counts_for_points": False,
        }
    if status is DeedStatus.WITHDRAWN:
        return {"status": status, "withdrawn_at": datetime.now(UTC)}
    return {"status": status}


@pytest.mark.parametrize(
    "status",
    [DeedStatus.PENDING, DeedStatus.REJECTED, DeedStatus.WITHDRAWN, DeedStatus.UNVERIFIED],
)
async def test_excludes_non_verified_statuses(
    client: AsyncClient, session: AsyncSession, status: DeedStatus
) -> None:
    reporter, doer = await make_member(session), await make_member(session)
    [a1] = await _area_ids(session, 1)
    await verified_deed(
        session, reporter, doer, area_id=a1, publish=False, **_status_overrides(status)
    )
    assert (await client.get(PATH)).json()["verified_deeds"] == 0


async def test_excludes_uncounted_and_referral_deeds(
    client: AsyncClient, session: AsyncSession
) -> None:
    reporter, doer = await make_member(session), await make_member(session)
    [a1] = await _area_ids(session, 1)
    # A verified-but-not-counted deed (e.g. same reporter/doer pairing excluded from points).
    await verified_deed(session, reporter, doer, area_id=a1, counts_for_points=False)
    # A referral credit deed (growth credit, not an on-the-ground deed).
    await verified_deed(
        session,
        reporter,
        doer,
        area_id=None,
        verification_method=VerificationMethod.REFERRAL,
    )
    assert (await client.get(PATH)).json()["verified_deeds"] == 0


async def test_only_the_current_ist_month_counts(
    client: AsyncClient, session: AsyncSession
) -> None:
    reporter, doer = await make_member(session), await make_member(session)
    [a1] = await _area_ids(session, 1)
    since, _ = ist_month(_now())
    await verified_deed(session, reporter, doer, area_id=a1, verified_at=since + timedelta(hours=1))
    await verified_deed(session, reporter, doer, area_id=a1, verified_at=since - timedelta(hours=1))
    assert (await client.get(PATH)).json()["verified_deeds"] == 1


async def test_response_carries_no_personal_data(
    client: AsyncClient, session: AsyncSession
) -> None:
    reporter, doer = await make_member(session), await make_member(session)
    [a1] = await _area_ids(session, 1)
    await verified_deed(session, reporter, doer, area_id=a1, beneficiaries_count=2)

    res = await client.get(PATH)
    body = res.json()
    # Exactly the aggregate fields — no user, deed, area id, location or free text.
    assert set(body) == {
        "city",
        "month",
        "year",
        "month_label",
        "verified_deeds",
        "people_helped",
        "active_areas",
        "as_of",
    }
    blob = res.text.lower()
    for leaked in (reporter.handle.lower(), doer.handle.lower(), str(doer.user_id)):
        assert leaked not in blob
