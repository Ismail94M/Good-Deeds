"""Public SEO schemas. The impact response is aggregate-only: it carries no user, deed, area,
location or identifier — just city-wide monthly totals."""

from pydantic import BaseModel


class BangaloreImpact(BaseModel):
    """Together, Bangalore is making a difference — one IST month's totals. Aggregate only."""

    city: str
    month: int
    year: int
    month_label: str
    verified_deeds: int
    people_helped: int
    active_areas: int
    as_of: str
