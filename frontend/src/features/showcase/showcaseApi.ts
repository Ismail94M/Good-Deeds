/**
 * Achievement share cards (docs/M6C-DESIGN.md §5 S1–S5, D126–D136; backend/app/modules/showcase,
 * shapes in its `schemas.py`). Every type the composer and the Shared pages list read lives here.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiGet, apiPost } from '../../lib/api'
import type { RegionKind } from '../scoring/scoringApi'

const seg = encodeURIComponent

// ----------------------------------------------------------------- S1 options

export type ShowcaseTierOption = {
  slug: string
  label: string
  /** How it reads on the card, e.g. "Sprout tier". */
  card_label: string
}

export type ShowcaseBadgeOption = {
  id: string
  slug: string
  label: string
  description: string
  card_label: string
}

/** A Kindness Hero title from a finalised month (§9, Q102: no "Top 3" rank titles). */
export type ShowcaseTitleOption = {
  id: string
  label: string
  /** `YYYY-MM`. */
  period_month: string
  region_name: string
  level: RegionKind
}

export type ShowcaseProfile = {
  handle: string
  display_name: string
  city: string | null
  area: string | null
}

/** `GET /showcase/options` (S1): what the member can share right now. */
export type ShowcaseOptions = {
  /** The `showcase.enabled` kill switch (D134). */
  enabled: boolean
  verified_deeds: number
  /** "23 verified good deeds"; null when there are none. */
  verified_deeds_label: string | null
  tier: ShowcaseTierOption | null
  badges: ShowcaseBadgeOption[]
  titles: ShowcaseTitleOption[]
  has_avatar: boolean
  /** `showcase.allow_avatar` (Q101): the photo choice shows only when both are true. */
  allow_avatar: boolean
  profile: ShowcaseProfile
  max_items: number
  max_active_shares: number
  active_shares: number
}

// ----------------------------------------------------------------- S2/S3 body

export type ShowcaseItemKind = 'deed_count' | 'tier' | 'badge' | 'title'

/** One chosen item; `id` (from S1) only for badges and titles. Unknown fields are a 422. */
export type ShowcaseItem = { kind: 'deed_count' | 'tier' } | { kind: 'badge' | 'title'; id: string }

/** The "About you" choices (§3.2 step 2). */
export type ShowcaseAbout = {
  show_name: boolean
  show_avatar: boolean
  show_city: boolean
  show_area: boolean
  show_profile_link: boolean
}

export type ShowcaseSelection = ShowcaseAbout & { items: ShowcaseItem[] }

/** D136: one "What this means" line per term on the card, plus the who-verifies line. */
export type ShowcaseExplanation = { term: string; text: string }

export type ShowcaseCardItem = { kind: ShowcaseItemKind; label: string }

/** Q105: the three suggested post texts. In S2 they hold a literal `{link}`. */
export type SuggestedTexts = { humble: string; grateful: string; inviting: string }

/** `POST /showcase/preview` (S2): a small, unstored preview image and what LinkedIn will read. */
export type ShowcasePreview = {
  title: string
  description: string
  /** PNG data URL. */
  image: string
  image_width: number
  image_height: number
  items: ShowcaseCardItem[]
  explanations: ShowcaseExplanation[]
  suggested_texts?: Partial<SuggestedTexts>
}

// ----------------------------------------------------------------- shares

export type ShowcaseShareStatus = 'rendering' | 'live' | 'changed' | 'switched_off'

export type ShowcaseShare = ShowcaseAbout & {
  id: string
  code: string
  /** The public `/s/{code}` page. */
  url: string
  /** "rendering" until the worker has drawn the card (about 5 s). */
  status: ShowcaseShareStatus
  created_at: string
  revoked_at: string | null
  /** False when switched off for any other reason; the reason is never shown (Q93). */
  switched_off_by_you: boolean
  items: ShowcaseCardItem[]
  /** Owner only (Q106). */
  view_count: number
  last_viewed_at: string | null
  /** The 1200 × 627 card; null until rendered or after a switch-off. */
  image_url: string | null
  /** The 1080 × 1080 card for "Download image". */
  square_image_url: string | null
}

/** `POST /showcase/shares` (S3, 201). */
export type CreatedShare = ShowcaseShare & {
  explanations: ShowcaseExplanation[]
  /** With the link already filled in. */
  suggested_texts?: Partial<SuggestedTexts>
  linkedin_share_url: string
}

/** `GET /showcase/shares` (S4). */
export type ShowcaseSharesList = { shares: ShowcaseShare[]; max_active_shares: number }

export type CreateShareBody = ShowcaseSelection & { post_text?: string }

/** After create, how often to check whether the worker has drawn the card, and for how long. */
export const CARD_POLL_MS = 1500
export const CARD_POLL_TIMEOUT_MS = 40_000

export const showcaseApi = {
  options: () => apiGet<ShowcaseOptions>('/showcase/options'),
  preview: (body: ShowcaseSelection) => apiPost<ShowcasePreview>('/showcase/preview', body),
  create: (body: CreateShareBody) =>
    apiPost<CreatedShare>('/showcase/shares', { ...body, consent: true }),
  list: () => apiGet<ShowcaseSharesList>('/showcase/shares'),
  revoke: (id: string) => apiPost<ShowcaseShare>(`/showcase/shares/${seg(id)}/revoke`),
}

export const showcaseKeys = {
  all: ['showcase'] as const,
  options: ['showcase', 'options'] as const,
  preview: (body: ShowcaseSelection) => ['showcase', 'preview', body] as const,
  shares: ['showcase', 'shares'] as const,
}

export function useShowcaseOptions(enabled = true) {
  return useQuery({
    queryKey: showcaseKeys.options,
    queryFn: showcaseApi.options,
    enabled,
    retry: false,
  })
}

/** The member's shares; refreshed every few seconds while a card is still being drawn. */
export function useShowcaseShares() {
  return useQuery({
    queryKey: showcaseKeys.shares,
    queryFn: showcaseApi.list,
    retry: false,
    refetchInterval: (query) =>
      query.state.data?.shares.some((s) => s.status === 'rendering') ? 3000 : false,
  })
}

export function useCreateShare() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: showcaseApi.create,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: showcaseKeys.shares })
      void queryClient.invalidateQueries({ queryKey: showcaseKeys.options })
    },
  })
}

export function useRevokeShare() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: showcaseApi.revoke,
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: showcaseKeys.shares })
      void queryClient.invalidateQueries({ queryKey: showcaseKeys.options })
    },
  })
}
