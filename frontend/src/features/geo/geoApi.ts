/**
 * Types and calls for the M6d geographic API (docs/M6D-DESIGN.md), plus the area-vs-area
 * rankings served by the scoring module (§10). Every read needs a signed-in user.
 *
 * Anonymity (Revision 2026-12-02): a map point is a verified deed, never a person. No response
 * carries a contributor id, name, handle, avatar or a deed id, and scatter points are displaced
 * (never a true coordinate). The ranking rows are aggregate only — never individual people.
 */

import { apiGet, queryString } from '../../lib/api'

export type RegionKind = 'country' | 'state' | 'city' | 'ward'

/** A GeoJSON geometry (Polygon/MultiPolygon) as returned for a ward boundary. */
export type Geometry = { type: string; coordinates: unknown }

/** One ward: administrative boundary + centroid `[lng, lat]`. Not a deed location. */
export type AreaFeature = {
  id: number
  name: string
  boundary: Geometry
  centroid: [number, number]
}
export type AreaLayer = { areas: AreaFeature[] }

export type AreaCount = { area_id: number | null; area_name: string; deed_count: number }
export type Aggregates = {
  period: string
  category: string | null
  total: number
  areas: AreaCount[]
}

/** One anonymous scatter dot: a displaced point and anonymous attributes only. */
export type ScatterPoint = {
  point: [number, number]
  category: string
  category_label: string
  verified_on: string
  area_name: string
  impact_band: string | null
  beneficiaries_band: string | null
}
export type Scatter = { period: string; category: string | null; points: ScatterPoint[] }

export type CategoryCount = { category: string; category_label: string; deed_count: number }
export type Stats = {
  period: string
  total: number
  active_areas: number
  most_active: AreaCount[]
  by_category: CategoryCount[]
  previous_total: number | null
  change: number | null
}

/** One ranked area (aggregate only — no contributor identities). */
export type AreaRankingRow = {
  rank: number
  shared: boolean
  area_name: string
  area_code: string
  score: number
  deeds: number
  contributors: number
  impact: number
  active_days: number
  change: number | null
}
export type AreaRankingBoard = {
  parent_code: string
  parent_name: string
  level: RegionKind
  period: string
  items: AreaRankingRow[]
}

export type GeoFilter = { period: string; category: string | null }
export type RankingQuery = { parent?: string | null; level?: string; period: string }

export const geoApi = {
  areas: () => apiGet<AreaLayer>('/geo/areas'),
  aggregates: ({ period, category }: GeoFilter) =>
    apiGet<Aggregates>(`/geo/aggregates${queryString({ period, category })}`),
  points: ({ period, category }: GeoFilter) =>
    apiGet<Scatter>(`/geo/points${queryString({ period, category })}`),
  stats: (period: string) => apiGet<Stats>(`/geo/stats${queryString({ period })}`),
  areaRankings: ({ parent, level, period }: RankingQuery) =>
    apiGet<AreaRankingBoard>(`/leaderboards/areas${queryString({ parent, level, period })}`),
}

export const geoKeys = {
  areas: ['geo', 'areas'] as const,
  aggregates: (f: GeoFilter) => ['geo', 'aggregates', f.period, f.category] as const,
  points: (f: GeoFilter) => ['geo', 'points', f.period, f.category] as const,
  stats: (period: string) => ['geo', 'stats', period] as const,
  areaRankings: (q: RankingQuery) =>
    ['geo', 'area-rankings', q.parent ?? '', q.level ?? 'ward', q.period] as const,
}
