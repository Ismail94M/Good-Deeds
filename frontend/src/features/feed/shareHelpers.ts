/** Browser share helpers (clipboard, Web Share API). */

/** True when the browser has the Web Share API (the "More options" row needs it). */
export function canWebShare(): boolean {
  return typeof navigator !== 'undefined' && typeof navigator.share === 'function'
}

/** Write the link to the clipboard; false when the browser refused. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false
  }
}

/**
 * LinkedIn's share link (M6C L1, D131). It takes only `url`: LinkedIn can't pre-fill text, so
 * the member writes or pastes the post themselves.
 */
export function linkedInShareHref(url: string): string {
  return `https://www.linkedin.com/sharing/share-offsite/?url=${encodeURIComponent(url)}`
}
