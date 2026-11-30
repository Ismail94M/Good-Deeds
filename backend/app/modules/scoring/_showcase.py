"""What a member may show on an achievement share card (M6C, docs/M6C-DESIGN.md D127, §9).

Read-only. Only settled facts: the public tier (non-provisional points), badges not revoked and
Kindness Hero titles (which exist only for finalised months, D64). Never points or ranks: the
result carries labels, ids and the tier order only, so ``showcase`` can lower a tier without
seeing a number.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.runtime_config import load_version
from app.modules.deeds import service as deeds
from app.modules.scoring import _badges, _labels
from app.modules.scoring._limits import LeaderboardConfig, load_leaderboard
from app.modules.scoring.models import HeroTitle, UserBadge


@dataclass(frozen=True)
class ShareableBadge:
    id: uuid.UUID
    slug: str
    label: str
    description: str
    # The badge's ladder step (its configured threshold; 0 if no longer configured), so a
    # card can show higher milestones first.
    threshold: int = 0


@dataclass(frozen=True)
class ShareableTitle:
    id: uuid.UUID
    title_key: str
    level_kind: str
    period_month: date
    region_name: str
    label: str
    # The place on the final board (1 = Kindness Hero); showcase shares first places only.
    place: int = 1


@dataclass(frozen=True)
class ShareableAwards:
    tier_slug: str
    tier_label: str
    # Every configured tier, lowest first, as ``(slug, label)``.
    tiers: tuple[tuple[str, str], ...]
    badges: tuple[ShareableBadge, ...]
    titles: tuple[ShareableTitle, ...]
    # The Area (ward) title minimums, for the "Kindness Hero" explanation (D136).
    hero_min_deeds: int
    hero_min_reporters: int
    # The minimums per level kind (``ward``, ``city``, ...): ``(deeds, distinct reporters)``.
    hero_minimums: dict[str, tuple[int, int]]


async def _config_for(
    session: AsyncSession, version: int, cache: dict[int, LeaderboardConfig]
) -> LeaderboardConfig:
    if version not in cache:
        try:
            cache[version] = await load_version(session, LeaderboardConfig, version)
        except (LookupError, ValueError):
            _, cache[version] = await load_leaderboard(session)
    return cache[version]


async def shareable_awards(
    session: AsyncSession, user_id: uuid.UUID, *, now: datetime | None = None
) -> ShareableAwards:
    """The user's tier, unrevoked badges (award order) and unrevoked titles (newest first)."""
    _, config = await load_leaderboard(session)
    tier = (await _badges.tiers_for(session, [user_id], now=now or datetime.now(UTC)))[user_id]
    by_slug = {b.slug: b for b in config.badges}
    badges: list[ShareableBadge] = []
    for row in await session.scalars(
        select(UserBadge)
        .where(UserBadge.user_id == user_id, UserBadge.revoked_at.is_(None))
        .order_by(UserBadge.awarded_at, UserBadge.badge_slug)
    ):
        badge = by_slug.get(row.badge_slug)
        badges.append(
            ShareableBadge(
                id=row.id,
                slug=row.badge_slug,
                label=badge.label if badge else row.badge_slug,
                description=_labels.badge_description(badge) if badge else "",
                threshold=badge.threshold if badge else 0,
            )
        )
    rows = list(
        await session.scalars(
            select(HeroTitle)
            .where(HeroTitle.user_id == user_id, HeroTitle.revoked_at.is_(None))
            .order_by(HeroTitle.period_month.desc(), HeroTitle.place, HeroTitle.region_id)
        )
    )
    regions = await deeds.regions_by_id(session, {t.region_id for t in rows})
    cache: dict[int, LeaderboardConfig] = {}
    titles: list[ShareableTitle] = []
    for t in rows:
        region = regions[t.region_id].name if t.region_id in regions else ""
        awarded_with = await _config_for(session, t.config_version, cache)
        titles.append(
            ShareableTitle(
                id=t.id,
                title_key=t.title_key,
                level_kind=t.level_kind.value,
                period_month=t.period_month,
                region_name=region,
                label=_labels.title_label(
                    awarded_with, t.level_kind.value, t.title_key, region, t.period_month
                ),
                place=t.place,
            )
        )
    ward = next((level for level in config.levels if level.kind == "ward"), None)
    return ShareableAwards(
        tier_slug=tier.slug,
        tier_label=tier.label,
        tiers=tuple((t.slug, t.label) for t in config.tiers),
        badges=tuple(badges),
        titles=tuple(titles),
        hero_min_deeds=ward.min_counted_deeds if ward else 0,
        hero_min_reporters=ward.min_distinct_reporters if ward else 0,
        hero_minimums={
            level.kind: (level.min_counted_deeds, level.min_distinct_reporters)
            for level in config.levels
        },
    )
