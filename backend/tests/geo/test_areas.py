"""M6d area layer (docs/M6D-DESIGN.md §4): the anonymous ward-geometry endpoint.

The map's area layer exposes administrative ward polygons + centroids only — no deeds, no
identity, no deed coordinates (Revision 2026-12-02). These tests pin the seeded config, the
response shape, the anonymity of the payload, and that the endpoint needs a signed-in user.
"""

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.geo._limits import load_geo
from tests.deeds.helpers import members


async def test_geo_config_is_seeded(session: AsyncSession) -> None:
    version, config = await load_geo(session)
    assert version >= 1
    assert config.enabled
    assert config.displacement == "ward_jitter"
    assert config.min_ward_points >= 1
    assert 7 in config.period_days
    assert "medical_help" in config.sensitive_categories


async def test_area_layer_returns_ward_geometry(session: AsyncSession, client: AsyncClient) -> None:
    [user] = await members(session, 1)
    res = await client.get("/api/geo/areas", headers=user.headers)
    assert res.status_code == 200
    body = res.json()
    assert body["areas"], "expected seeded wards"
    first = body["areas"][0]
    assert isinstance(first["id"], int)
    assert first["name"]
    assert first["boundary"]["type"] in {"Polygon", "MultiPolygon"}
    assert len(first["centroid"]) == 2  # [lng, lat]


async def test_area_layer_leaks_no_identity_or_deed_data(
    session: AsyncSession, client: AsyncClient
) -> None:
    [user] = await members(session, 1)
    res = await client.get("/api/geo/areas", headers=user.headers)
    assert res.status_code == 200
    text = res.text
    for forbidden in ("user_id", "handle", "deed_id", "doer", "reporter", "avatar", "ward_code"):
        assert forbidden not in text, f"geo area layer must not expose {forbidden!r}"


async def test_area_layer_requires_sign_in(client: AsyncClient) -> None:
    res = await client.get("/api/geo/areas")
    assert res.status_code == 401
