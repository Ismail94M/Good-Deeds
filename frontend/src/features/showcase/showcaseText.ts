/** Wording and links for the achievement share composer (docs/M6C-DESIGN.md §3, D132, Q105). */

import type { ShowcaseShareStatus } from './showcaseApi'

export const SHOWCASE_SETUP_PROMPT =
  'Finish setting up your account (verify your phone) to share your achievements.'

/** The server's stand-in for the share URL in suggested texts (S2) and in `post_text`. */
export const LINK_TOKEN = '{link}'

/** How `{link}` reads to the member until the share exists. */
export const LINK_PLACEHOLDER = '[link to your share page]'

export type PostTone = 'humble' | 'grateful' | 'inviting'

export const TONES: { id: PostTone; label: string }[] = [
  { id: 'humble', label: 'Humble' },
  { id: 'grateful', label: 'Grateful' },
  { id: 'inviting', label: 'Invite others' },
]

/** The longest `post_text` S3 accepts. */
export const POST_TEXT_MAX = 3000

/**
 * Q105 fallback only: the server's `suggested_texts` are the source of truth. First-person and
 * about kindness, never about scores (§2.0 item 5, §3.5): no points, ranks or "certified".
 */
export const FALLBACK_TEXTS: Record<PostTone, string> = {
  humble: `I've been trying to do small good deeds around my neighbourhood, and the people I helped took a moment to confirm them on Good Deeds. It's a gentle reminder that little acts of kindness add up. Here's a small snapshot: ${LINK_TOKEN}`,
  grateful: `I'm grateful to everyone who let me lend a hand, and to the neighbours who took the time to recognise it on Good Deeds. Being able to help is a gift in itself. Thank you: ${LINK_TOKEN}`,
  inviting: `Small kindnesses make a real difference. On Good Deeds, the people we help confirm our good deeds in person. If you've been meaning to do a little more good around you, I'd love for you to join in. Here's mine: ${LINK_TOKEN}`,
}

const replaceAll = (text: string, from: string, to: string) => text.split(from).join(to)

/** A server text with `{link}` shown as "[link to your share page]". */
export function forDisplay(text: string): string {
  return replaceAll(text, LINK_TOKEN, LINK_PLACEHOLDER)
}

/** The member's text with the placeholder back as `{link}` (sent as `post_text`). */
export function forServer(text: string): string {
  return replaceAll(text, LINK_PLACEHOLDER, LINK_TOKEN).slice(0, POST_TEXT_MAX)
}

/** Puts the share link where the placeholder is (left alone if the member removed it). */
export function fillLink(text: string, url: string): string {
  return replaceAll(replaceAll(text, LINK_PLACEHOLDER, url), LINK_TOKEN, url)
}

export function deedCountText(n: number): string {
  return `${n} verified good ${n === 1 ? 'deed' : 'deeds'}`
}

export const TOO_MANY_SHARES =
  'You have the most shared pages allowed. Switch one off in Shared pages first.'
export const SHOWCASE_OFF = 'Sharing is switched off for now.'

/** Friendly text for the S3 error codes (the rest use the server's message). */
export const CREATE_ERRORS: Record<string, string> = {
  consent_required: 'Please confirm you understand the page will be public, then try again.',
  showcase_disabled: SHOWCASE_OFF,
  item_not_shareable:
    'Something you picked can’t be shared any more. Please refresh the page and choose again.',
  duplicate_item: 'An item was picked twice. Please refresh the page and choose again.',
  too_many_items: 'That’s more items than one page can show. Please untick some.',
  too_many_shares: TOO_MANY_SHARES,
  avatar_not_available: 'Your profile photo can’t be shown right now. Please untick it.',
}

/**
 * Composer pre-selection from a profile "Share" link (§3.1): `?item=deed_count|tier`,
 * `?badge={slug}` or `?title={titleKey}`.
 */
export function titleKey(title: { level: string; period_month: string; region_name: string }) {
  return `${title.level}|${title.period_month}|${title.region_name}`
}

export const shareHref = {
  composer: '/me/share',
  item: (item: 'deed_count' | 'tier') => `/me/share?item=${item}`,
  badge: (slug: string) => `/me/share?badge=${encodeURIComponent(slug)}`,
  title: (title: { level: string; period_month: string; region_name: string }) =>
    `/me/share?title=${encodeURIComponent(titleKey(title))}`,
}

export const STATUS_LABEL: Record<ShowcaseShareStatus, string> = {
  rendering: 'Preparing…',
  live: 'Live',
  changed: 'Changed',
  switched_off: 'Switched off',
}

/** A share switched off for any reason but the member's own tap: neutral, no reason (Q93). */
export const NO_LONGER_AVAILABLE = 'No longer available'

const shortDate = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'Asia/Kolkata',
})

/** "29 Nov 2026" in IST. */
export function formatShareDate(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? '' : shortDate.format(date)
}
