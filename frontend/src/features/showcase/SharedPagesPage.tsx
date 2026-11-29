import { useState } from 'react'
import { Link } from 'react-router'
import { ConfirmDialog } from '../../components/ConfirmDialog'
import { ErrorAlert, Loading, Page } from '../../components/ui'
import { errorMessage } from '../../lib/api'
import { EmptyBox, focusRing, LinkIcon, secondaryButton } from '../feed/feedUi'
import { useToast } from '../feed/useToast'
import { useRevokeShare, useShowcaseShares, type ShowcaseShare } from './showcaseApi'
import { formatShareDate, NO_LONGER_AVAILABLE, shareHref, STATUS_LABEL } from './showcaseText'

const STATUS_TONE: Record<ShowcaseShare['status'], string> = {
  rendering: 'bg-sky-50 text-sky-800 ring-sky-200',
  live: 'bg-emerald-50 text-emerald-800 ring-emerald-200',
  changed: 'bg-amber-50 text-amber-800 ring-amber-200',
  switched_off: 'bg-slate-100 text-slate-700 ring-slate-200',
}

/**
 * `/me/shares` "Shared pages" (docs/M6C-DESIGN.md §3.3): each share with its status, what it
 * shows, when it was made and how often it was opened (owner only, Q106), plus Open and Switch
 * off. There's no editing: a link never changes meaning after it's posted.
 */
export function SharedPagesPage() {
  const shares = useShowcaseShares()
  const revoke = useRevokeShare()
  const [confirming, setConfirming] = useState<ShowcaseShare | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [toast, showToast] = useToast()

  const switchOff = (share: ShowcaseShare) => {
    setError(null)
    revoke.mutate(share.id, {
      onSuccess: () => {
        setConfirming(null)
        showToast('Page switched off')
      },
      onError: (err) => setError(errorMessage(err)),
    })
  }

  return (
    <Page
      title="Shared pages"
      intro="Achievement pages you’ve shared. Switching one off makes its link show “This page is no longer available”."
    >
      {shares.isPending ? (
        <Loading />
      ) : shares.isError ? (
        <ErrorAlert>{errorMessage(shares.error)}</ErrorAlert>
      ) : shares.data.shares.length === 0 ? (
        <EmptyBox
          icon={<LinkIcon />}
          title="No shared pages yet"
          body="Share your verified good deeds, badges and titles on LinkedIn or anywhere else."
          action={
            <Link to={shareHref.composer} className={secondaryButton}>
              Share your achievements
            </Link>
          }
        />
      ) : (
        <>
          <p className="text-sm text-slate-600">
            {liveCount(shares.data.shares)} of {shares.data.max_active_shares} shared pages live.
          </p>
          <ul className="flex flex-col gap-3">
            {shares.data.shares.map((share) => (
              <ShareRow key={share.id} share={share} onSwitchOff={() => setConfirming(share)} />
            ))}
          </ul>
          <Link to={shareHref.composer} className={`${secondaryButton} w-full sm:w-auto`}>
            Share your achievements
          </Link>
        </>
      )}
      <p className="text-sm text-slate-600">
        LinkedIn keeps its own copy of the preview and of anything you posted there. We can’t remove
        those copies.
      </p>
      {confirming && (
        <ConfirmDialog
          title="Switch off this page?"
          body="Its link will show “This page is no longer available” straight away. You can’t switch it back on, but you can make a new share."
          busy={revoke.isPending}
          error={error}
          onDismiss={() => {
            setConfirming(null)
            setError(null)
          }}
          actions={[
            { label: 'Switch off', variant: 'danger', onClick: () => switchOff(confirming) },
            {
              label: 'Keep it on',
              variant: 'secondary',
              autoFocus: true,
              onClick: () => {
                setConfirming(null)
                setError(null)
              },
            },
          ]}
        />
      )}
      {toast}
    </Page>
  )
}

/** Shares that still count towards `max_active_shares`. */
function liveCount(shares: ShowcaseShare[]): number {
  return shares.filter((s) => s.status !== 'switched_off').length
}

function ShareRow({ share, onSwitchOff }: { share: ShowcaseShare; onSwitchOff: () => void }) {
  const off = share.status === 'switched_off'
  // Switched off for any other reason: neutral wording, no reason and no list (Q93).
  const unavailable = off && !share.switched_off_by_you
  const created = formatShareDate(share.created_at)
  return (
    <li
      aria-label={`Shared page from ${created}`}
      className="flex flex-col gap-2 rounded-2xl border border-slate-200 bg-white px-4 py-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span
          className={`inline-flex min-h-7 items-center rounded-full px-3 text-sm font-semibold ring-1 ${STATUS_TONE[share.status]}`}
        >
          {unavailable ? NO_LONGER_AVAILABLE : STATUS_LABEL[share.status]}
        </span>
        <span className="text-sm text-slate-600">
          Created {created} · {share.view_count} {share.view_count === 1 ? 'view' : 'views'}
        </span>
      </div>
      {share.status === 'changed' && (
        <p className="text-sm text-amber-800">Some items are no longer shown.</p>
      )}
      {!unavailable && share.items.length > 0 && (
        <ul className={`flex flex-col text-[15px] ${off ? 'text-slate-500' : 'text-slate-900'}`}>
          {share.items.map((item, index) => (
            <li key={`${item.kind}-${index}`} className="break-words">
              {item.label}
            </li>
          ))}
        </ul>
      )}
      {!off && (
        <div className="flex flex-wrap gap-2">
          <a href={share.url} target="_blank" rel="noopener noreferrer" className={secondaryButton}>
            Open
          </a>
          <button
            type="button"
            onClick={onSwitchOff}
            className={`inline-flex min-h-11 items-center justify-center rounded-lg border border-slate-200 bg-white px-4 font-semibold text-red-700 hover:bg-red-50 ${focusRing}`}
          >
            Switch off
          </button>
        </div>
      )}
    </li>
  )
}
