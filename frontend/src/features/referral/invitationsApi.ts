/** M7B — in-person invite confirmation API (deeds module). */

import { apiGet, apiPost } from '../../lib/api'

export type InviteePreview = {
  handle: string
  display_name: string
  avatar?: string | null
}

export type PendingInvitation = {
  referral_id: string
  invitee: InviteePreview
  created_at: string
}

export type PendingInvitations = {
  items: PendingInvitation[]
  /** Generic recognition options for the confirm sheet (slugs). */
  recognition_kinds: string[]
}

export type ReferralState = { referral_id: string; status: string }

export type ConfirmBody = {
  recognition_kind?: string | null
  recognition_note?: string | null
}

export const invitationsApi = {
  pending: () => apiGet<PendingInvitations>('/me/invitations'),
  confirm: (id: string, body: ConfirmBody) =>
    apiPost<ReferralState>(`/referrals/${id}/confirm`, body),
  decline: (id: string) => apiPost<ReferralState>(`/referrals/${id}/decline`),
}

/** Plain-language labels for the generic recognition options (slug → label). */
export const RECOGNITION_LABELS: Record<string, string> = {
  helped_someone: 'Helped someone',
  kind_neighbour: 'A kind neighbour',
  trusted_friend: 'A friend I trust',
  met_at_event: 'Met at an event',
  other: 'Other',
}
