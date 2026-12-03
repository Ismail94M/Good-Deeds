/** Recognise someone new (M7B, docs/M7B-DESIGN.md). Show a stranger this rotating QR; when they
 * scan it with their phone camera they can join on the spot. Once they complete their first
 * verified good deed you earn a Verified Deed, and you confirm the invite from your notifications.
 * The QR rotates on a short window so a screenshot can't be reused. */

import { useQuery } from '@tanstack/react-query'
import { ErrorAlert } from '../../components/ui'
import { identityApi } from '../auth/identityApi'
import { QrImage } from '../qr/QrImage'

export function RecognisePage() {
  const { data, isPending, isError } = useQuery({
    queryKey: ['invite-qr'],
    queryFn: identityApi.inviteQr,
    // Refetch a little before the current code's window closes so a scanned code is always live.
    refetchInterval: (query) => Math.max(1, query.state.data?.refresh_after_seconds ?? 30) * 1000,
    refetchIntervalInBackground: false,
    staleTime: 0,
    gcTime: 0,
  })

  return (
    <main className="mx-auto max-w-xl p-4">
      <h1 className="mb-1 text-2xl font-semibold">Recognise someone new</h1>
      <p className="mb-5 text-sm text-slate-600">
        Show this code to someone in person. When they point their phone camera at it they can join
        Good Deeds right away. After they complete their first independently verified good deed, you
        earn a Verified Deed — and we’ll ask you to confirm the invite.
      </p>

      {isPending && <p className="text-sm text-slate-500">Preparing your code…</p>}
      {isError && <ErrorAlert>We couldn’t prepare your invite code. Please try again.</ErrorAlert>}

      {data && (
        <div className="space-y-4">
          <QrImage value={data.scan_url} label="Your rotating in-person invite QR code" />
          <p className="text-center text-xs text-slate-500">
            This code refreshes automatically for security. Keep this screen open while they scan.
          </p>
        </div>
      )}
    </main>
  )
}
