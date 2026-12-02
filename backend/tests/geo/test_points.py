"""M6d anonymous scatter (docs/M6D-DESIGN.md §7, Revision 2026-12-02): GET /api/geo/points.

A dot is a verified deed, never a person. These tests pin: ward-bounded placement that is inside
the ward and never the true coordinate and is unreconstructable (derived from the deed id only,
so it is stable across requests); the per-ward minimum threshold; the per-doer cap; exclusion of
sensitive categories; auth; and that no identity or deed id ever appears.
"""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.runtime_config import publish
from app.modules.deeds.models import Area
from app.modules.geo._limits import load_geo
from tests.deeds.helpers import CENTRE, Member, members
from tests.feed.helpers import verified_deed


async def _set_geo(session: AsyncSession, **changes: Any) -> None:
    _, config = await load_geo(session)
    await publish(session, config.model_copy(update=changes), actor_id=None, reason="test")
    await session.flush()


async def _two_areas(session: AsyncSession) -> list[tuple[int, str]]:
    rows = await session.execute(select(Area.id, Area.name).order_by(Area.id).limit(2))
    return list(rows)


async def _points(
    client: AsyncClient, user: Member, qs: str = "period=all"
) -> list[dict[str, Any]]:
    res = await client.get(f"/api/geo/points?{qs}", headers=user.headers)
    assert res.status_code == 200
    body: dict[str, Any] = res.json()
    pts: list[dict[str, Any]] = body["points"]
    return pts


def _for_area(points: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [p for p in points if p["area_name"] == name]


async def test_point_is_inside_ward_and_not_the_true_location(
    session: AsyncSession, client: AsyncClient
) -> None:
    await _set_geo(session, min_ward_points=1, per_doer_ward_cap=10)
    doer, r1 = await members(session, 2)
    (a1, name1), _ = await _two_areas(session)
    await verified_deed(session, r1, doer, area_id=a1)

    pts = _for_area(await _points(client, doer), name1)
    assert len(pts) == 1
    assert pts[0]["impact_band"] in {"low", "medium", "high"}  # anonymous quantile band
    lng, lat = pts[0]["point"]
    # Not the true location (CENTRE is where the helper puts the deed).
    assert (round(lat, 6), round(lng, 6)) != (round(CENTRE[0], 6), round(CENTRE[1], 6))
    # Inside the ward polygon.
    inside = await session.scalar(
        text(
            "SELECT ST_Contains(a.boundary::geometry, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)) "
            "FROM areas a WHERE a.id = :aid"
        ),
        {"lng": lng, "lat": lat, "aid": a1},
    )
    assert inside is True


async def test_point_is_stable_across_requests(session: AsyncSession, client: AsyncClient) -> None:
    await _set_geo(session, min_ward_points=1, per_doer_ward_cap=10)
    doer, r1 = await members(session, 2)
    (a1, name1), _ = await _two_areas(session)
    await verified_deed(session, r1, doer, area_id=a1)

    first = _for_area(await _points(client, doer), name1)[0]["point"]
    second = _for_area(await _points(client, doer), name1)[0]["point"]
    assert first == second  # deterministic: derived from the deed id, not re-randomised


async def test_ward_below_threshold_shows_no_points(
    session: AsyncSession, client: AsyncClient
) -> None:
    await _set_geo(session, min_ward_points=3, per_doer_ward_cap=10)
    members_ = await members(session, 6)
    r = members_[0]
    doers = members_[1:]
    (a1, name1), (a2, name2) = await _two_areas(session)
    # Ward a1: 3 distinct doers -> at/above threshold. Ward a2: 2 -> below.
    for d in doers[:3]:
        await verified_deed(session, r, d, area_id=a1)
    for d in doers[3:5]:
        await verified_deed(session, r, d, area_id=a2)

    pts = await _points(client, r)
    assert len(_for_area(pts, name1)) == 3
    assert len(_for_area(pts, name2)) == 0


async def test_per_doer_cap_limits_points(session: AsyncSession, client: AsyncClient) -> None:
    await _set_geo(session, min_ward_points=1, per_doer_ward_cap=2)
    doer, r1 = await members(session, 2)
    (a1, name1), _ = await _two_areas(session)
    for _i in range(5):
        await verified_deed(session, r1, doer, area_id=a1)

    pts = _for_area(await _points(client, doer), name1)
    assert len(pts) == 2  # one doer, capped at 2 in the ward


async def test_sensitive_categories_are_excluded_from_points(
    session: AsyncSession, client: AsyncClient
) -> None:
    await _set_geo(
        session, min_ward_points=1, per_doer_ward_cap=10, sensitive_categories=("medical_help",)
    )
    doer, r1 = await members(session, 2)
    (a1, name1), _ = await _two_areas(session)
    await verified_deed(session, r1, doer, area_id=a1, category="medical_help")
    await verified_deed(session, r1, doer, area_id=a1, category="animals")

    pts = _for_area(await _points(client, doer), name1)
    cats = {p["category"] for p in pts}
    assert "medical_help" not in cats
    assert "animals" in cats


async def test_points_require_sign_in_and_leak_no_identity(
    session: AsyncSession, client: AsyncClient
) -> None:
    await _set_geo(session, min_ward_points=1, per_doer_ward_cap=10)
    doer, r1 = await members(session, 2)
    (a1, _name1), _ = await _two_areas(session)
    await verified_deed(session, r1, doer, area_id=a1)

    assert (await client.get("/api/geo/points")).status_code == 401
    res = await client.get("/api/geo/points?period=all", headers=doer.headers)
    text_body = res.text
    for forbidden in ("user_id", "handle", "deed_id", "doer", "reporter", "avatar"):
        assert forbidden not in text_body, f"points must not expose {forbidden!r}"
