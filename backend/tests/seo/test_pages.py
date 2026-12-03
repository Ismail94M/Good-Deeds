"""Public SEO pages (docs/SEO-DESIGN.md §4-§7): the server-rendered impact page, robots.txt and
sitemap.xml. The impact page is indexable and crawler-visible without JavaScript; the sitemap
lists only the three approved public URLs; robots.txt points to it and blocks nothing."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds.models import Area
from app.modules.seo.service import canonical_base
from tests.deeds.helpers import make_member
from tests.feed.helpers import verified_deed

pytestmark = pytest.mark.anyio


async def test_robots_points_to_sitemap_and_blocks_nothing(client: AsyncClient) -> None:
    res = await client.get("/robots.txt")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/plain")
    body = res.text
    assert f"Sitemap: {canonical_base()}/sitemap.xml" in body
    assert "User-agent: *" in body
    assert "Allow: /" in body
    # robots.txt must NOT de-index (that is each page's own noindex); it blocks nothing.
    assert "Disallow:" not in body


async def test_sitemap_lists_only_the_three_public_urls(client: AsyncClient) -> None:
    res = await client.get("/sitemap.xml")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/xml")
    body = res.text
    base = canonical_base()
    locs = {
        line.split("<loc>")[1].split("</loc>")[0] for line in body.splitlines() if "<loc>" in line
    }
    assert locs == {f"{base}/", f"{base}/guidelines", f"{base}/impact/bangalore"}
    assert "<lastmod>" in body
    # No private or per-entity routes ever appear.
    for private in ("/profile", "/leaderboard", "/deeds/", "/me/", "/u/", "/s/"):
        assert private not in body


async def test_impact_page_is_indexable_and_crawler_visible(
    client: AsyncClient, session: AsyncSession
) -> None:
    reporter, doer = await make_member(session), await make_member(session)
    a1 = (await session.scalars(select(Area.id).order_by(Area.id).limit(1))).one()
    await verified_deed(session, reporter, doer, area_id=a1, beneficiaries_count=4)

    res = await client.get("/impact/bangalore")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert res.headers["x-robots-tag"] == "index, follow"
    html = res.text
    # Indexable metadata is present in the HTML itself (no JS needed).
    assert '<meta name="robots" content="index, follow">' in html
    assert f'<link rel="canonical" href="{canonical_base()}/impact/bangalore">' in html
    assert 'property="og:title"' in html
    # Real aggregate content is in the HTML.
    assert "Together, Bangalore is making a difference." in html
    assert "verified good deeds" in html


async def test_impact_page_leaks_no_personal_data(
    client: AsyncClient, session: AsyncSession
) -> None:
    reporter, doer = await make_member(session), await make_member(session)
    a1 = (await session.scalars(select(Area.id).order_by(Area.id).limit(1))).one()
    await verified_deed(session, reporter, doer, area_id=a1, beneficiaries_count=2)

    html = (await client.get("/impact/bangalore")).text.lower()
    for leaked in (reporter.handle.lower(), doer.handle.lower(), str(doer.user_id)):
        assert leaked not in html
