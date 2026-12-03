/** People you invited (M7B, docs/M7B-DESIGN.md). After someone joins through your in-person QR,
 * you confirm it here (the notification deep-links here too). Confirming unlocks your referral
 * credit once they do their first verified deed; you may add an optional, private recognition note
 * — it is not a good deed and earns no points. Declining says this wasn't someone you invited. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Button, ErrorAlert, Loading } from '../../components/ui'
import { Avatar } from '../media/avatar/Avatar'
import {
  type ConfirmBody,
  type PendingInvitation,
  invitationsApi,
  RECOGNITION_LABELS,
} from './invitationsApi'

const focusRing =
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-700'

export function InvitationsPage() {
  const qc = useQueryClient()
  const { data, isPending, isError } = useQuery({
    queryKey: ['invitations'],
    queryFn: invitationsApi.pending,
  })
  const [active, setActive] = useState<PendingInvitation | null>(null)

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['invitations'] })
    // The confirm may unlock a referral credit, so the profile deed count can change.
    void qc.invalidateQueries({ queryKey: ['me'] })
  }

  const items = data?.items ?? []

  return (
    <main className="mx-auto max-w-xl p-4">
      <h1 className="mb-1 text-2xl font-semibold">People you invited</h1>
      <p className="mb-5 text-sm text-slate-600">
        These people joined Good Deeds through your in-person invite. Confirm the ones you
        recognise.
      </p>

      {isPending && <Loading label="Loading your invitations…" />}
      {isError && <ErrorAlert>We couldn’t load your invitations. Please try again.</ErrorAlert>}

      {data && items.length === 0 && (
        <p className="rounded-2xl border border-slate-200 bg-white p-6 text-center text-sm text-slate-500">
          No invitations waiting. Recognise someone new to get started.
        </p>
      )}

      {items.length > 0 && (
        <ul className="space-y-3">
          {items.map((it) => (
            <li
              key={it.referral_id}
              className="flex items-center gap-3 rounded-2xl border border-slate-200 bg-white p-3 shadow-sm"
            >
              <Avatar user={it.invitee} size="row" />
              <div className="min-w-0 flex-1">
                <p className="truncate font-semibold text-slate-900">{it.invitee.display_name}</p>
                <p className="truncate text-sm text-slate-500">@{it.invitee.handle}</p>
              </div>
              <Button onClick={() => setActive(it)}>Confirm</Button>
            </li>
          ))}
        </ul>
      )}

      {active && (
        <ConfirmSheet
          invitation={active}
          kinds={data?.recognition_kinds ?? []}
          onClose={() => setActive(null)}
          onDone={() => {
            setActive(null)
            refresh()
          }}
        />
      )}
    </main>
  )
}

function ConfirmSheet({
  invitation,
  kinds,
  onClose,
  onDone,
}: {
  invitation: PendingInvitation
  kinds: string[]
  onClose: () => void
  onDone: () => void
}) {
  const [kind, setKind] = useState('')
  const [note, setNote] = useState('')

  const confirm = useMutation({
    mutationFn: (body: ConfirmBody) => invitationsApi.confirm(invitation.referral_id, body),
    onSuccess: onDone,
  })
  const decline = useMutation({
    mutationFn: () => invitationsApi.decline(invitation.referral_id),
    onSuccess: onDone,
  })
  const busy = confirm.isPending || decline.isPending

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center sm:items-center">
      <button
        type="button"
        aria-label="Close"
        className="absolute inset-0 bg-slate-900/40"
        onClick={onClose}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-invite-title"
        className="relative w-full max-w-md rounded-t-2xl bg-white p-5 shadow-xl sm:rounded-2xl"
      >
        <h2 id="confirm-invite-title" className="mb-1 text-lg font-semibold text-slate-900">
          Confirm this invite
        </h2>
        <p className="mb-4 text-sm text-slate-600">
          <span className="font-semibold">{invitation.invitee.display_name}</span> joined through
          your invite. Confirming unlocks your Verified Deed once they do their first good deed. You
          can add an optional note just for you — it isn’t a good deed and earns no points.
        </p>

        <label className="mb-1 block text-sm font-medium text-slate-700" htmlFor="recognition-kind">
          How do you know them? <span className="font-normal text-slate-400">(optional)</span>
        </label>
        <select
          id="recognition-kind"
          value={kind}
          onChange={(e) => setKind(e.target.value)}
          className={`mb-3 block min-h-11 w-full rounded-lg border border-slate-200 bg-white px-3 text-base text-slate-900 ${focusRing}`}
        >
          <option value="">Prefer not to say</option>
          {kinds.map((k) => (
            <option key={k} value={k}>
              {RECOGNITION_LABELS[k] ?? k}
            </option>
          ))}
        </select>

        <label className="mb-1 block text-sm font-medium text-slate-700" htmlFor="recognition-note">
          A note to remember them by <span className="font-normal text-slate-400">(optional)</span>
        </label>
        <textarea
          id="recognition-note"
          value={note}
          onChange={(e) => setNote(e.target.value.slice(0, 500))}
          rows={3}
          maxLength={500}
          placeholder="e.g. Met at the Koramangala clean-up"
          className={`mb-4 block w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-base text-slate-900 placeholder:text-slate-400 ${focusRing}`}
        />

        {(confirm.isError || decline.isError) && (
          <div className="mb-3">
            <ErrorAlert>Something went wrong. Please try again.</ErrorAlert>
          </div>
        )}

        <div className="flex flex-col gap-2">
          <Button
            disabled={busy}
            onClick={() =>
              confirm.mutate({
                recognition_kind: kind || null,
                recognition_note: note.trim() || null,
              })
            }
          >
            Submit recognition
          </Button>
          <Button variant="secondary" disabled={busy} onClick={() => confirm.mutate({})}>
            Skip for now
          </Button>
          <button
            type="button"
            disabled={busy}
            onClick={() => decline.mutate()}
            className={`min-h-11 text-sm font-medium text-slate-500 hover:text-slate-700 disabled:opacity-60 ${focusRing}`}
          >
            I don’t recognise this person
          </button>
        </div>
      </div>
    </div>
  )
}
