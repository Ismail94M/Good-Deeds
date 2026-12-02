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


class ScatterPoint(BaseModel):
    """One anonymous scatter dot: a verified deed at a privacy-displaced location.

    A dot is a deed, never a person (Revision 2026-12-02): there is no deed id, no contributor
    identity and no link to any identity-bearing page. ``point`` is ``[lng, lat]``, displaced
    inside the deed's ward and not reconstructable into the real location.
    """

    point: list[float] = Field(min_length=2, max_length=2)
    category: str
    category_label: str
    verified_on: str
    area_name: str
    impact_band: str | None
    beneficiaries_band: str | None


class Scatter(BaseModel):
    """The anonymous scatter layer for the current filters."""

    period: str
    category: str | None
    points: list[ScatterPoint]


class CategoryCount(BaseModel):
    """Verified-deed count for one category (the map's category distribution)."""

    category: str
    category_label: str
    deed_count: int


class Stats(BaseModel):
    """Aggregate statistics for the region/period (docs/M6D-DESIGN.md §5). Counts over verified,
    publicly-listed deeds — no identities, no coordinates. ``change`` is the total minus the
    previous equal-length period (null for all-time)."""

    period: str
    total: int
    active_areas: int
    most_active: list[AreaCount]
    by_category: list[CategoryCount]
    previous_total: int | None
    change: int | None
