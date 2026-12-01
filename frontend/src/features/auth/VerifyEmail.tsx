/** M6B email verification: the link landing page and the "verify your email" banner. */

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { LinkButton, Loading } from '../../components/ui'
import { errorMessage } from '../../lib/api'
import { useAuth } from './authContext'
import { identityApi } from './identityApi'

/** `/verify-email?token=…` — consumes the token and shows the outcome. Works signed out. */
export function VerifyEmailPage() {
  const [params] = useSearchParams()
  const token = params.get('token')
  const queryClient = useQueryClient()
  const started = useRef(false)
  const verify = useMutation({
    mutationFn: (value: string) => identityApi.verifyEmail(value),
    onSuccess: (data) => {
      if (data.verified) void queryClient.invalidateQueries({ queryKey: ['me'] })
    },
  })

  useEffect(() => {
    if (token && !started.current) {
      started.current = true
      verify.mutate(token)
    }
  }, [token, verify])

  const verified = verify.data?.verified === true
  const failed = !token || verify.data?.verified === false || verify.isError

  return (
    <main className="mx-auto flex w-full max-w-md flex-col items-center gap-4 px-4 py-16 text-center">
      <h1 className="text-2xl font-bold tracking-tight text-slate-900">Email verification</h1>
      {verify.isPending && <Loading label="Verifying your email…" />}
      {verified && (
        <>
          <p className="text-slate-700">
            Thanks — your email address is verified. You’re all set.
          </p>
          <LinkButton to="/">Go to Good Deeds</LinkButton>
        </>
      )}
      {failed && !verify.isPending && (
        <>
          <p className="text-slate-700">
            {token
              ? 'This verification link is invalid or has expired. You can send a new one from your settings.'
              : 'This link is missing its verification code.'}
          </p>
          {verify.isError && <p className="text-sm text-red-700">{errorMessage(verify.error)}</p>}
          <Link to="/" className="font-semibold text-brand-700 hover:text-brand-900">
            Back to Good Deeds
          </Link>
        </>
      )}
    </main>
  )
}

/**
 * A gentle, dismissible bar for signed-in members whose email isn't verified yet, with a
 * one-tap resend. Non-transactional emails only reach verified addresses (M6B D144).
 */
export function VerifyEmailBanner() {
  const { user } = useAuth()
  const [dismissed, setDismissed] = useState(false)
  const resend = useMutation({ mutationFn: identityApi.resendVerification })

  if (!user || !user.email || user.email_verified || dismissed) return null

  return (
    <div className="border-b border-amber-200 bg-amber-50">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2 text-sm lg:px-6">
        <p className="grow text-amber-900">
          {resend.isSuccess
            ? 'Verification email sent — check your inbox.'
            : 'Verify your email so you don’t miss recognitions and updates.'}
        </p>
        {!resend.isSuccess && (
          <button
            type="button"
            onClick={() => resend.mutate()}
            disabled={resend.isPending}
            className="min-h-9 rounded-lg px-3 font-semibold text-amber-900 underline underline-offset-2 hover:text-amber-700 disabled:opacity-60"
          >
            {resend.isPending ? 'Sending…' : 'Resend email'}
          </button>
        )}
        <button
          type="button"
          onClick={() => setDismissed(true)}
          aria-label="Dismiss"
          className="min-h-9 rounded-lg px-2 text-amber-800 hover:text-amber-600"
        >
          ✕
        </button>
      </div>
    </div>
  )
}
