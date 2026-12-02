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
from app.core.errors import NotFound
from app.core.ratelimit import Limiter, client_ip
from app.modules.geo import _reads
from app.modules.geo._limits import GeoConfig, load_geo
from app.modules.geo.schemas import AreaLayer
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


@router.get("/geo/areas", response_model=AreaLayer)
async def areas(
    session: Session, request: Request, limiter: Limiter, user: CurrentUser
) -> AreaLayer:
    """The city's ward layer: boundaries + centroids for the map. Administrative geometry only;
    no deeds, no identity, no coordinates of any deed."""
    config = await _enabled_config(session)
    await _limit(limiter, request, user.id, config)
    return await _reads.area_layer(session, config)
