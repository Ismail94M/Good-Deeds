"""Identity-free, coordinate-safe geo reads (docs/M6D-DESIGN.md §4).

These compose other modules' service reads and shape anonymous responses. They never select or
join user-identity columns and never expose a deed's true coordinate.
"""

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds import service as deeds
from app.modules.feed import service as feed
from app.modules.geo._limits import GeoConfig
from app.modules.geo.schemas import Aggregates, AreaCount, AreaFeature, AreaLayer

ALL_TIME = "all"
# A floor well before any deed; used as the lower bound of the "all-time" window.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def window_for(period: str, now: datetime) -> tuple[datetime, datetime]:
    """``[since, until)`` for a period: ``all`` is all of time, else the last ``int(period)`` days.
    The caller validates ``period`` against the config first."""
    if period == ALL_TIME:
        return _EPOCH, now
    return now - timedelta(days=int(period)), now


async def area_layer(session: AsyncSession, config: GeoConfig) -> AreaLayer:
    """The city's ward layer: boundary polygons + centroids for the map. Administrative geometry
    only (no deed data, no identity, no deed coordinates)."""
    boundaries = await deeds.area_boundaries_geojson(
        session, simplify_degrees=config.boundary_simplify_degrees
    )
    return AreaLayer(
        areas=[
            AreaFeature(
                id=b.id,
                name=b.name,
                boundary=json.loads(b.boundary_geojson),
                centroid=[b.centroid_lng, b.centroid_lat],
            )
            for b in boundaries
        ]
    )


async def aggregates(
    session: AsyncSession,
    config: GeoConfig,
    *,
    period: str,
    category: str | None,
    now: datetime | None = None,
) -> Aggregates:
    """Per-ward counts of verified, publicly-listed deeds for the filters. Composes feed's
    visibility (listed deed ids) with deeds' geometry aggregation; returns counts only, no
    identities and no coordinates (docs/M6D-DESIGN.md §4, §6)."""
    now = now or datetime.now(UTC)
    since, until = window_for(period, now)
    listed = await feed.listed_deed_ids(session)
    rows = await deeds.area_aggregates(session, listed, since=since, until=until, category=category)
    areas = [
        AreaCount(area_id=r.area_id, area_name=r.area_name, deed_count=r.deed_count) for r in rows
    ]
    areas.sort(key=lambda a: (-a.deed_count, a.area_name))
    return Aggregates(
        period=period,
        category=category,
        total=sum(a.deed_count for a in areas),
        areas=areas,
    )
