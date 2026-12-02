/**
 * TanStack Query hooks for the M6d geographic API. Reads only. The map, heatmap/scatter, stats
 * and area rankings all share the same period/category filter so they update together
 * (docs/M6D-DESIGN.md §4). Everything here is anonymous: no identities, no deed coordinates.
 */

import { useQuery } from '@tanstack/react-query'
import { retryUnlessClientError } from '../feed/feedQueries'
import { geoApi, geoKeys, type GeoFilter, type RankingQuery } from './geoApi'

/** `GET /geo/areas`: the ward boundary layer. Rarely changes, so cache it hard. */
export function useGeoAreas(enabled = true) {
  return useQuery({
    queryKey: geoKeys.areas,
    queryFn: geoApi.areas,
    staleTime: 30 * 60_000,
    retry: retryUnlessClientError,
    enabled,
  })
}

/** `GET /geo/aggregates`: per-ward counts driving the choropleth and cluster bubbles. */
export function useGeoAggregates(filter: GeoFilter, enabled = true) {
  return useQuery({
    queryKey: geoKeys.aggregates(filter),
    queryFn: () => geoApi.aggregates(filter),
    staleTime: 60_000,
    retry: retryUnlessClientError,
    enabled,
  })
}

/** `GET /geo/points`: the anonymous, displaced scatter/heatmap points. */
export function useGeoPoints(filter: GeoFilter, enabled = true) {
  return useQuery({
    queryKey: geoKeys.points(filter),
    queryFn: () => geoApi.points(filter),
    staleTime: 60_000,
    retry: retryUnlessClientError,
    enabled,
  })
}

/** `GET /geo/stats`: totals, active/most-active areas, category split, change over time. */
export function useGeoStats(period: string, enabled = true) {
  return useQuery({
    queryKey: geoKeys.stats(period),
    queryFn: () => geoApi.stats(period),
    staleTime: 60_000,
    retry: retryUnlessClientError,
    enabled,
  })
}

/** `GET /leaderboards/areas`: the fair area-vs-area ranking (§10), aggregate only. */
export function useAreaRankings(query: RankingQuery, enabled = true) {
  return useQuery({
    queryKey: geoKeys.areaRankings(query),
    queryFn: () => geoApi.areaRankings(query),
    staleTime: 60_000,
    retry: retryUnlessClientError,
    enabled,
  })
}
