"""Public SEO routes.

``router`` (under ``/api``): ``GET /public/impact/bangalore`` — the aggregate JSON, no auth.
``root_router`` (at the root, reached through the web origin like showcase's ``/s/{code}``):
the server-rendered ``GET /impact/bangalore`` page, ``GET /robots.txt`` and ``GET /sitemap.xml``.

All three are public and read-only, return aggregate totals only, and carry their own per-page
robots rule in both the HTML/response (``X-Robots-Tag``) and, for the page, a ``<meta robots>``.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.seo import _page, service
from app.modules.seo.schemas import BangaloreImpact

router = APIRouter(tags=["seo"])
root_router = APIRouter(tags=["seo"], include_in_schema=False)
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("/public/impact/bangalore", response_model=BangaloreImpact)
async def public_impact(session: Session) -> BangaloreImpact:
    """Together, Bangalore is making a difference — this IST month's aggregate totals (no auth)."""
    return await service.bangalore_impact(session)


@root_router.get("/impact/bangalore")
async def impact_page(session: Session) -> Response:
    impact = await service.bangalore_impact(session)
    html, headers = _page.impact_page(service.canonical_base(), impact)
    return Response(content=html, headers=headers)


@root_router.get("/robots.txt")
async def robots() -> Response:
    body, headers = _page.robots_txt(service.canonical_base())
    return Response(content=body, headers=headers)


@root_router.get("/sitemap.xml")
async def sitemap() -> Response:
    body, headers = _page.sitemap_xml(
        service.canonical_base(), service.PUBLIC_PATHS, datetime.now(UTC)
    )
    return Response(content=body, headers=headers)
