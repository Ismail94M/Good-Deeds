"""Response models for the geo API.

Anonymous by construction: no contributor identity, no deed id, no true coordinate
(docs/M6D-DESIGN.md Revision 2026-12-02). The area layer carries administrative ward geometry
only, which is public and already implied by the ward name.
"""

from pydantic import BaseModel, Field


class AreaFeature(BaseModel):
    """One ward: its id, display name, boundary GeoJSON geometry and centroid ``[lng, lat]``."""

    id: int
    name: str
    boundary: dict[str, object]
    centroid: list[float] = Field(min_length=2, max_length=2)


class AreaLayer(BaseModel):
    """The map's ward layer for the city."""

    areas: list[AreaFeature]


class AreaCount(BaseModel):
    """One ward's count of verified, publicly-listed deeds for the active filters. Count only —
    no identities, no coordinates."""

    area_id: int | None
    area_name: str
    deed_count: int


class Aggregates(BaseModel):
    """Per-ward deed counts driving the map's clusters, heatmap and stats. Anonymous: aggregate
    counts over verified, publicly-listed deeds; ``period`` is a day count or ``all``."""

    period: str
    category: str | None
    total: int
    areas: list[AreaCount]
