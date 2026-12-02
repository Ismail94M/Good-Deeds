"""Identity-free, coordinate-safe geo reads (docs/M6D-DESIGN.md §4).

These compose other modules' service reads and shape anonymous responses. They never select or
join user-identity columns and never expose a deed's true coordinate.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds import service as deeds
from app.modules.feed import service as feed
from app.modules.geo._limits import GeoConfig
from app.modules.geo.schemas import (
    Aggregates,
    AreaCount,
    AreaFeature,
    AreaLayer,
    CategoryCount,
    Scatter,
    ScatterPoint,
    Stats,
)
from app.modules.scoring import service as scoring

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


def _impact_bands(impacts: dict[uuid.UUID, int]) -> dict[uuid.UUID, str]:
    """Coarse low/medium/high bands from the impact values of this result — relative quantiles,
    never the personal point totals (D69). Uniform or tiny sets fall back to ``medium``."""
    if not impacts:
        return {}
    values = sorted(impacts.values())
    n = len(values)
    low_cut = values[n // 3]
    high_cut = values[(2 * n) // 3]
    if low_cut == high_cut:
        return {deed_id: "medium" for deed_id in impacts}

    def band(value: int) -> str:
        if value < low_cut:
            return "low"
        if value >= high_cut:
            return "high"
        return "medium"

    return {deed_id: band(value) for deed_id, value in impacts.items()}


def _beneficiary_band(n: int | None) -> str | None:
    """Coarse bucket for a self-reported beneficiary count (never the exact number)."""
    if n is None:
        return None
    if n <= 2:
        return "1-2"
    if n <= 5:
        return "3-5"
    if n <= 10:
        return "6-10"
    return "10+"


async def points(
    session: AsyncSession,
    config: GeoConfig,
    *,
    period: str,
    category: str | None,
    now: datetime | None = None,
) -> Scatter:
    """The anonymous scatter layer: verified, publicly-listed deeds placed with ward-bounded
    displacement (docs/M6D-DESIGN.md §7). A dot is a deed, never a person — no deed id, no
    identity, no true coordinate. Sensitive categories are excluded (aggregate-only, Q6).

    Each dot gets a coarse impact band (low/medium/high quantile of this result's impact, never a
    personal point total — D69): the deed id is looked up against scoring here and then dropped,
    so it never reaches the client."""
    now = now or datetime.now(UTC)
    since, until = window_for(period, now)
    listed = await feed.listed_deed_ids(session)
    raw = await deeds.anonymized_points(
        session,
        listed,
        since=since,
        until=until,
        category=category,
        sensitive=config.sensitive_categories,
        min_ward_points=config.min_ward_points,
        per_doer_ward_cap=config.per_doer_ward_cap,
        max_points=config.max_points,
    )
    labels = await deeds.category_labels(session)
    impacts = await scoring.deed_impacts(session, [p.deed_id for p in raw])
    bands = _impact_bands({p.deed_id: impacts.get(p.deed_id, 0) for p in raw})
    return Scatter(
        period=period,
        category=category,
        points=[
            ScatterPoint(
                point=[p.lng, p.lat],
                category=p.category,
                category_label=labels.get(p.category, p.category),
                verified_on=p.verified_on.isoformat(),
                area_name=p.area_name,
                impact_band=bands.get(p.deed_id),
                beneficiaries_band=_beneficiary_band(p.beneficiaries_count),
            )
            for p in raw
        ],
    )


async def stats(
    session: AsyncSession,
    config: GeoConfig,
    *,
    period: str,
    now: datetime | None = None,
    top_n: int = 5,
) -> Stats:
    """Aggregate statistics for the period (docs/M6D-DESIGN.md §5): total, active areas, the most
    active areas, the category distribution, and the change vs. the previous equal-length period.
    Counts over verified, publicly-listed deeds — anonymous."""
    now = now or datetime.now(UTC)
    since, until = window_for(period, now)
    listed = await feed.listed_deed_ids(session)

    area_rows = await deeds.area_aggregates(session, listed, since=since, until=until)
    total = sum(r.deed_count for r in area_rows)
    most_active = sorted(area_rows, key=lambda r: (-r.deed_count, r.area_name))[:top_n]

    labels = await deeds.category_labels(session)
    cat_rows = await deeds.category_counts(session, listed, since=since, until=until)
    by_category = sorted(
        (
            CategoryCount(category=slug, category_label=labels.get(slug, slug), deed_count=count)
            for slug, count in cat_rows
        ),
        key=lambda c: (-c.deed_count, c.category),
    )

    previous_total: int | None = None
    change: int | None = None
    if period != ALL_TIME:
        prev_rows = await deeds.area_aggregates(
            session, listed, since=since - (until - since), until=since
        )
        previous_total = sum(r.deed_count for r in prev_rows)
        change = total - previous_total

    return Stats(
        period=period,
        total=total,
        active_areas=len(area_rows),
        most_active=[
            AreaCount(area_id=r.area_id, area_name=r.area_name, deed_count=r.deed_count)
            for r in most_active
        ],
        by_category=by_category,
        previous_total=previous_total,
        change=change,
    )
