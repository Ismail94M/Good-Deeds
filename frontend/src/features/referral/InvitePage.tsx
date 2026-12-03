/** Invite a friend (M7A, docs/M7A-DESIGN.md). Share your personal link/QR in person; when the
 * person you invite joins and completes their first verified good deed, you earn a Verified Deed. */

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { ErrorAlert } from '../../components/ui'
import { identityApi } from '../auth/identityApi'
import { QrImage } from '../qr/QrImage'

const focusRing =
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-700'
const button = `inline-flex min-h-11 items-center justify-center gap-2 rounded-lg border border-slate-200 bg-white px-4 font-semibold text-slate-800 hover:bg-slate-50 ${focusRing}`

export function InvitePage() {
  const { data, isPending, isError } = useQuery({
    queryKey: ['referral-link'],
    queryFn: identityApi.referralLink,
  })
  const [copied, setCopied] = useState(false)

  async function copy() {
    if (!data) return
    try {
      await navigator.clipboard.writeText(data.url)
      setCopied(true)
      setTimeout(() => setCopied(false), 1800)
    } catch {
      // Clipboard can be blocked; the link stays visible to copy by hand.
    }
  }

  const canShare = typeof navigator !== 'undefined' && 'share' in navigator
  async function share() {
    if (!data || !canShare) return
    try {
      await navigator.share({ title: 'Join me on Good Deeds', url: data.url })
    } catch {
      // The user dismissed the share sheet.
    }
  }

  return (
    <main className="mx-auto max-w-xl p-4">
      <h1 className="mb-1 text-2xl font-semibold">Invite a friend</h1>
      <p className="mb-5 text-sm text-slate-600">
        Show this to someone in person. When they join Good Deeds and complete their first
        independently verified good deed, you earn one Verified Deed — no points for the invite
        itself, only for the good they go on to do.
      </p>

      {isPending && <p className="text-sm text-slate-500">Loading your invite…</p>}
      {isError && <ErrorAlert>We couldn’t load your invite. Please try again.</ErrorAlert>}

      {data && (
        <div className="space-y-5">
          <QrImage value={data.url} label="Your Good Deeds invite QR code" />
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <p className="mb-2 text-xs font-medium tracking-wide text-slate-500 uppercase">
              Your invite link
            </p>
            <p className="mb-3 break-all text-sm text-slate-800">{data.url}</p>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => void copy()} className={button}>
                {copied ? 'Copied!' : 'Copy link'}
              </button>
              {canShare && (
                <button type="button" onClick={() => void share()} className={button}>
                  Share
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </main>
  )
}
