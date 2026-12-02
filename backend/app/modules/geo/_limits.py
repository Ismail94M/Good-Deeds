"""Typed values of the ``geo`` config namespace (docs/M6D-DESIGN.md §5).

Every key is required and has no default: the ``config_versions`` rows (seeded as ``geo`` v1 by
migration 0038) are the only source. Full anonymity (Revision 2026-12-02) is a code invariant,
not a config toggle; these values only tune precision, thresholds and limits.
"""

from typing import Literal, Self

from pydantic import Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.runtime_config import RuntimeConfig, load

# Rate specs are "<count>/<seconds>".
RATE_SPEC = r"^[1-9][0-9]*/[1-9][0-9]*$"


class GeoConfig(RuntimeConfig):
    """Config namespace ``geo``."""

    namespace = "geo"

    # Kill switch: off means the geographic endpoints return 404.
    enabled: bool
    rate_read_user: str = Field(pattern=RATE_SPEC)
    rate_read_ip: str = Field(pattern=RATE_SPEC)
    # Map area layer: optional ward-polygon simplification (SRID-4326 degrees) to shrink payloads.
    boundary_simplify_degrees: float = Field(ge=0, le=0.01)
    # Anonymity thresholds (k-anonymity-style minimums before geography is shown at fine grain).
    min_ward_points: int = Field(ge=1, le=10_000)  # individual dots only when a ward has >= this
    min_cell_count: int = Field(ge=1, le=10_000)  # a grid/heatmap cell shown only at >= this
    per_doer_ward_cap: int = Field(ge=1, le=1000)  # server-side cap on one doer's dots per ward
    # Scatter display-coordinate method (Q5 = A: ward-bounded, derived from deed_id only).
    displacement: Literal["ward_jitter", "grid_snap", "centroid"]
    grid_snap_degrees: float = Field(ge=0, le=0.1)
    max_points: int = Field(ge=1, le=100_000)  # cap on scatter points returned per request
    # Categories shown aggregate-only, never as individual dots (Q6).
    sensitive_categories: tuple[str, ...]
    # Rolling windows (days) offered by filters and stats; all-time is handled separately.
    period_days: tuple[int, ...]
    # Minimum bbox span (degrees) a query may ask for, to blunt zoom/triangulation abuse.
    bbox_min_span_degrees: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if len(set(self.sensitive_categories)) != len(self.sensitive_categories):
            raise ValueError("sensitive_categories must not repeat")
        if not self.period_days:
            raise ValueError("period_days must not be empty")
        if len(set(self.period_days)) != len(self.period_days):
            raise ValueError("period_days must not repeat")
        if any(days <= 0 for days in self.period_days):
            raise ValueError("period_days must be positive")
        return self


async def load_geo(session: AsyncSession) -> tuple[int, GeoConfig]:
    """``(version, config)`` of the active ``geo`` config. Fails closed if missing."""
    return await load(session, GeoConfig)
