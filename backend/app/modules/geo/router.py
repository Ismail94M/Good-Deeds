"""Geographic intelligence API (docs/M6D-DESIGN.md), mounted under /api.

Signed-in only (Q10); limited per account and per IP (``geo.rate_read_user`` /
``geo.rate_read_ip``). Every response is anonymous: a map point is a deed, never a person, and
no deed coordinate is exposed (Revision 2026-12-02). Routers stay thin: the enabled check and
limits run first, then the read in ``_reads``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.errors import AppError, NotFound
from app.core.ratelimit import Limiter, client_ip
from app.modules.deeds import service as deeds
from app.modules.geo import _reads
from app.modules.geo._limits import GeoConfig, load_geo
from app.modules.geo._reads import ALL_TIME
from app.modules.geo.schemas import Aggregates, AreaLayer, Scatter, Stats
from app.modules.identity.service import CurrentUser

router = APIRouter(tags=["geo"])
Session = Annotated[AsyncSession, Depends(get_session)]


async def _enabled_config(session: AsyncSession) -> GeoConfig:
    _, config = await load_geo(session)
    if not config.enabled:
        raise NotFound("geographic features are not available", code="geo_disabled")
    return config


async def _limit(limiter: Limiter, request: Request, user_id: uuid.UUID, config: GeoConfig) -> None:
    await limiter.hit(f"geo:u:{user_id}", config.rate_read_user)
    await limiter.hit(f"geo:ip:{client_ip(request)}", config.rate_read_ip)


async def _check_filters(
    session: AsyncSession, config: GeoConfig, period: str, category: str | None
) -> None:
    """Validate the shared period/category query params (400 on a bad value)."""
    allowed_periods = {str(days) for days in config.period_days} | {ALL_TIME}
    if period not in allowed_periods:
        raise AppError(f"period must be one of {sorted(allowed_periods)}", code="bad_period")
    if category is not None and category not in await deeds.category_labels(session):
        raise AppError("unknown category", code="bad_category")


@router.get("/geo/areas", response_model=AreaLayer)
async def areas(
    session: Session, request: Request, limiter: Limiter, user: CurrentUser
) -> AreaLayer:
    """The city's ward layer: boundaries + centroids for the map. Administrative geometry only;
    no deeds, no identity, no coordinates of any deed."""
    config = await _enabled_config(session)
    await _limit(limiter, request, user.id, config)
    return await _reads.area_layer(session, config)


@router.get("/geo/aggregates", response_model=Aggregates)
async def aggregates(
    session: Session,
    request: Request,
    limiter: Limiter,
    user: CurrentUser,
    period: str = "30",
    category: str | None = None,
) -> Aggregates:
    """Per-ward counts of verified, publicly-listed deeds for the clusters/heatmap/stats.

    ``period`` is a day count from the configured windows or ``all``; ``category`` optionally
    filters to one deed category. Anonymous: aggregate counts only — no identities, no deed
    coordinates.
    """
    config = await _enabled_config(session)
    await _limit(limiter, request, user.id, config)
    await _check_filters(session, config, period, category)
    return await _reads.aggregates(session, config, period=period, category=category)


@router.get("/geo/points", response_model=Scatter)
async def points(
    session: Session,
    request: Request,
    limiter: Limiter,
    user: CurrentUser,
    period: str = "30",
    category: str | None = None,
) -> Scatter:
    """The anonymous scatter layer: verified, publicly-listed deeds placed with ward-bounded
    displacement.

    A dot is a deed, never a person (Revision 2026-12-02): no deed id, no contributor identity,
    no link to any identity-bearing page, and no true coordinate. Sensitive categories are shown
    only in aggregate. ``period`` and ``category`` match the aggregates endpoint.
    """
    config = await _enabled_config(session)
    await _limit(limiter, request, user.id, config)
    await _check_filters(session, config, period, category)
    return await _reads.points(session, config, period=period, category=category)


@router.get("/geo/stats", response_model=Stats)
async def stats(
    session: Session,
    request: Request,
    limiter: Limiter,
    user: CurrentUser,
    period: str = "30",
) -> Stats:
    """Aggregate statistics for the period: total, active areas, most-active areas, category
    distribution and the change vs. the previous equal-length period. Anonymous — counts only."""
    config = await _enabled_config(session)
    await _limit(limiter, request, user.id, config)
    await _check_filters(session, config, period, None)
    return await _reads.stats(session, config, period=period)
