"""Identity-free, coordinate-safe geo reads (docs/M6D-DESIGN.md §4).

These compose other modules' service reads and shape anonymous responses. They never select or
join user-identity columns and never expose a deed's true coordinate.
"""

import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds import service as deeds
from app.modules.geo._limits import GeoConfig
from app.modules.geo.schemas import AreaFeature, AreaLayer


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
