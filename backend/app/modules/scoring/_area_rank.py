"""Area-vs-area rankings (M6d, docs/M6D-DESIGN.md §10): rank *areas* against each other with a
fair, log-scaled composite — never raw deed counts.

Ledger-based (reuses ``points_ledger`` ``counts_for_prize_rank``, which already drops held and
rejected deeds and reporter rows), so this never touches feed visibility and stays within the
scoring module boundary. Each counted deed is netted (awards minus reversals) exactly as the
member leaderboards do, then rolled to the ranked level through ``deeds.region_ancestor_map``.

Anonymous: the output is aggregate per area — counts, an impact sum and a score — never
contributor identities. ``change`` is the previous-period rank minus this one (positive = the
area moved up); ``None`` when the area was not ranked in the previous window or for all-time.
"""

import math
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds import service as deeds
from app.modules.scoring._limits import AreaRankingConfig
from app.modules.scoring.models import LedgerRole, PointsLedger


@dataclass(frozen=True)
class _Agg:
    deeds: int
    impact: int
    contributors: int
    active_days: int


@dataclass(frozen=True)
class AreaRank:
    """One ranked area. Aggregate only — no contributor identities."""

    region_id: int
    name: str
    code: str
    rank: int
    shared: bool
    score: float
    deeds: int
    contributors: int
    impact: int
    active_days: int
    change: int | None


async def _counted_deeds(
    session: AsyncSession, since: datetime, until: datetime
) -> list[tuple[int, uuid.UUID, date, int]]:
    """``(region_id, doer_id, earned_on, net_points)`` for each deed counted for prize rank whose
    verification falls in ``[since, until)`` and whose net ``deed_units`` is positive."""
    stmt = (
        select(
            PointsLedger.region_id,
            PointsLedger.user_id,
            PointsLedger.earned_on,
            func.sum(PointsLedger.points),
        )
        .where(
            PointsLedger.role == LedgerRole.DOER,
            PointsLedger.counts_for_prize_rank.is_(True),
            PointsLedger.verified_at >= since,
            PointsLedger.verified_at < until,
        )
        .group_by(
            PointsLedger.deed_id,
            PointsLedger.region_id,
            PointsLedger.user_id,
            PointsLedger.earned_on,
        )
        .having(func.sum(PointsLedger.deed_units) > 0)
    )
    rows = await session.execute(stmt)
    return [
        (region_id, user_id, earned_on, int(points))
        for region_id, user_id, earned_on, points in rows
    ]


async def _aggregate(
    session: AsyncSession,
    *,
    since: datetime,
    until: datetime,
    ancestor_at_level: dict[int, int],
    valid_region_ids: frozenset[int],
) -> dict[int, _Agg]:
    """Aggregate counted deeds into ``region_id -> _Agg`` at the ranked level, keeping only regions
    under the requested parent."""
    deed_count: dict[int, int] = {}
    impact: dict[int, int] = {}
    contributors: dict[int, set[uuid.UUID]] = {}
    active_days: dict[int, set[date]] = {}
    for region_id, user_id, earned_on, points in await _counted_deeds(session, since, until):
        target = ancestor_at_level.get(region_id)
        if target is None or target not in valid_region_ids:
            continue
        deed_count[target] = deed_count.get(target, 0) + 1
        impact[target] = impact.get(target, 0) + points
        contributors.setdefault(target, set()).add(user_id)
        active_days.setdefault(target, set()).add(earned_on)
    return {
        rid: _Agg(
            deeds=deed_count[rid],
            impact=impact[rid],
            contributors=len(contributors[rid]),
            active_days=len(active_days[rid]),
        )
        for rid in deed_count
    }


def _score(agg: _Agg, config: AreaRankingConfig, period_days: int) -> float:
    """The fair composite: log-scaled volume/impact/breadth (so a huge area can't just dominate)
    plus a consistency ratio (active days over the window). Beneficiary reach is reserved (its
    source is not yet in the ledger); its weight is applied to 0 until then."""
    consistency = min(agg.active_days / period_days, 1.0) if period_days > 0 else 0.0
    return (
        config.weight_deeds * math.log1p(agg.deeds)
        + config.weight_impact * math.log1p(agg.impact)
        + config.weight_contributors * math.log1p(agg.contributors)
        + config.weight_beneficiaries * math.log1p(0)
        + config.weight_consistency * consistency
    )


def _rank(scores: dict[int, float]) -> dict[int, tuple[int, bool]]:
    """Dense ranks (ties share a rank) ordered by score desc then region id. Returns
    ``region_id -> (rank, shared)``."""
    rounded = {rid: round(s, 9) for rid, s in scores.items()}
    tie_counts = Counter(rounded.values())
    ordered = sorted(scores, key=lambda rid: (-scores[rid], rid))
    ranks: dict[int, tuple[int, bool]] = {}
    rank = 0
    previous: float | None = None
    for rid in ordered:
        key = rounded[rid]
        if key != previous:
            rank += 1
            previous = key
        ranks[rid] = (rank, tie_counts[key] > 1)
    return ranks


def _eligible(aggs: dict[int, _Agg], config: AreaRankingConfig) -> dict[int, _Agg]:
    return {
        rid: a
        for rid, a in aggs.items()
        if a.deeds >= config.min_deeds and a.contributors >= config.min_contributors
    }


async def rank_areas(
    session: AsyncSession,
    *,
    parent_id: int,
    level: deeds.RegionKind,
    since: datetime,
    until: datetime,
    period_days: int,
    all_time: bool,
    config: AreaRankingConfig,
) -> list[AreaRank]:
    """Rank the areas of ``level`` under ``parent_id`` for the window, with rank-change vs. the
    previous equal-length window (skipped for all-time)."""
    ancestor_at_level = await deeds.region_ancestor_map(session, level)
    valid = await deeds.regions_at_under(session, parent_id, level)
    valid_ids = frozenset(valid)

    current = _eligible(
        await _aggregate(
            session,
            since=since,
            until=until,
            ancestor_at_level=ancestor_at_level,
            valid_region_ids=valid_ids,
        ),
        config,
    )
    scores = {rid: _score(a, config, period_days) for rid, a in current.items()}
    ranks = _rank(scores)

    previous_ranks: dict[int, int] = {}
    if not all_time:
        length = until - since
        prev = _eligible(
            await _aggregate(
                session,
                since=since - length,
                until=since,
                ancestor_at_level=ancestor_at_level,
                valid_region_ids=valid_ids,
            ),
            config,
        )
        prev_scores = {rid: _score(a, config, period_days) for rid, a in prev.items()}
        previous_ranks = {rid: rank for rid, (rank, _shared) in _rank(prev_scores).items()}

    rows: list[AreaRank] = []
    for rid, agg in current.items():
        rank, shared = ranks[rid]
        view = valid[rid]
        prior = previous_ranks.get(rid)
        rows.append(
            AreaRank(
                region_id=rid,
                name=view.name,
                code=view.code,
                rank=rank,
                shared=shared,
                score=round(scores[rid], 4),
                deeds=agg.deeds,
                contributors=agg.contributors,
                impact=agg.impact,
                active_days=agg.active_days,
                change=(prior - rank) if prior is not None else None,
            )
        )
    rows.sort(key=lambda r: (r.rank, r.name))
    return rows[: config.page_size]
