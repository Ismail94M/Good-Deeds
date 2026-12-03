"""Public SEO service: the privacy-safe Bangalore monthly impact, plus the canonical base URL and
the list of public pages for the sitemap. Reuses ``deeds.service`` for the aggregate (the IST
month window and the verified-deed counting rules live there) and never exposes anything else."""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.deeds import service as deeds
from app.modules.seo.schemas import BangaloreImpact

CITY = "Bangalore"

# The only pages that belong in the sitemap and may be indexed (SEO-DESIGN §4-§5).
PUBLIC_PATHS: list[str] = ["/", "/guidelines", "/impact/bangalore"]

_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def canonical_base() -> str:
    """The production canonical origin, from ``GD_WEB_BASE_URL`` (no trailing slash)."""
    return get_settings().web_base_url.rstrip("/")


async def bangalore_impact(
    session: AsyncSession, *, now: datetime | None = None
) -> BangaloreImpact:
    """City-wide totals for the current IST calendar month. Aggregate only; a month with no
    verified deeds returns zeros (a valid empty state)."""
    now = now or datetime.now(UTC)
    since, until = deeds.ist_month(now)
    agg = await deeds.monthly_impact(session, since=since, until=until)
    return BangaloreImpact(
        city=CITY,
        month=since.month,
        year=since.year,
        month_label=f"{_MONTH_NAMES[since.month - 1]} {since.year}",
        verified_deeds=agg.verified_deeds,
        people_helped=agg.people_helped,
        active_areas=agg.active_areas,
        as_of=now.astimezone(UTC).isoformat(),
    )
