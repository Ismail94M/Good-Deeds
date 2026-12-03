import { useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { Button, ErrorAlert, PasswordField, TextField, TextLink } from '../../components/ui'
import { ApiError, errorMessage } from '../../lib/api'
import { AuthShell } from './AuthShell'
import { useAuth } from './authContext'
import { identityApi } from './identityApi'
import { ConsentFields } from './ConsentFields'
import { SocialButtons } from './social/SocialButtons'
import {
  collectErrors,
  consentErrors,
  PASSWORD_HINT,
  validateDisplayName,
  validateEmail,
  validateHandle,
  validatePassword,
  type ConsentValues,
} from './validation'

type Values = ConsentValues & {
  display_name: string
  handle: string
  email: string
  password: string
}
type Field = keyof Values

const EMPTY: Values = {
  display_name: '',
  handle: '',
  email: '',
  password: '',
  date_of_birth: '',
  accept_terms: false,
  accept_privacy: false,
}

/** Which form field an API error code belongs to. (PT-003: sign-up no longer returns
 * `email_taken` — an existing email gets the same neutral success as a new one.) */
const CODE_FIELDS: Record<string, Field> = {
  handle_taken: 'handle',
  underage: 'date_of_birth',
}

export function SignupPage() {
  const { signup } = useAuth()
  const [params] = useSearchParams()
  // M7A: a /join?ref=<handle> link, or M7B: an /invite/{token} in-person QR, pre-attributes
  // the inviter (the QR token takes precedence).
  const ref = params.get('ref') ?? undefined
  const inviteToken = params.get('invite_token') ?? undefined
  const { data: inviter } = useQuery({
    queryKey: ['invite-preview', inviteToken ?? ref],
    queryFn: () =>
      inviteToken
        ? identityApi.invitePreview(inviteToken)
        : identityApi.referralPreview(ref as string),
    enabled: Boolean(inviteToken || ref),
    retry: false,
  })
  const [values, setValues] = useState<Values>(EMPTY)
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({})
  const [formError, setFormError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [done, setDone] = useState(false)

  function update(patch: Partial<Values>) {
    setValues((v) => ({ ...v, ...patch }))
    setErrors((e) => {
      const next = { ...e }
      for (const key of Object.keys(patch) as Field[]) delete next[key]
      return next
    })
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setFormError(null)
    const found: Partial<Record<Field, string>> = {
      ...collectErrors({
        display_name: validateDisplayName(values.display_name),
        handle: validateHandle(values.handle),
        email: validateEmail(values.email),
        password: validatePassword(values.password),
      }),
      ...consentErrors(values),
    }
    setErrors(found)
    if (Object.keys(found).length > 0) {
      setFormError('Please fix the highlighted details.')
      return
    }

    setSubmitting(true)
    try {
      // PT-003: verify-first sign-up. No session is returned; show a neutral confirmation and
      // let the user open the email link, then sign in.
      await signup({
        display_name: values.display_name.trim(),
        handle: values.handle.trim(),
        email: values.email.trim(),
        password: values.password,
        date_of_birth: values.date_of_birth,
        accept_terms: true,
        accept_privacy: true,
        ...(inviteToken ? { invite_token: inviteToken } : ref ? { ref } : {}),
      })
      setDone(true)
    } catch (err) {
      if (err instanceof ApiError) {
        const field = err.code ? CODE_FIELDS[err.code] : undefined
        if (field) setErrors({ [field]: err.detail })
        else if (Object.keys(err.fieldErrors).length) setErrors(err.fieldErrors)
      }
      setFormError(errorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  const query = params.size ? `?${params.toString()}` : ''

  if (done) {
    return (
      <AuthShell title="Check your email" intro="You're almost there.">
        <div className="space-y-4">
          <p className="text-slate-700">
            If this email can be used, we’ve sent a message to{' '}
            <span className="font-semibold">{values.email.trim()}</span> with a link to confirm your
            address.
          </p>
          <p className="text-slate-700">
            Open it to finish setting up, then sign in. Already confirmed?
          </p>
          <TextLink to={`/login${query}`}>Go to sign in</TextLink>
        </div>
      </AuthShell>
    )
  }

  return (
    <AuthShell
      title="Join Good Deeds"
      intro="Celebrate the kindness you see around Bangalore. Do good, share good."
    >
      {inviter && (
        <div className="mb-5 rounded-lg bg-brand-50 px-4 py-3 text-sm text-brand-800">
          <span className="font-semibold">{inviter.display_name}</span> invited you to Good Deeds.
          Join and do your first verified good deed to put a Verified Deed on their profile.
        </div>
      )}
      <form noValidate onSubmit={(e) => void handleSubmit(e)} className="space-y-5">
        {formError && <ErrorAlert>{formError}</ErrorAlert>}
        <TextField
          label="Your name"
          name="display_name"
          autoComplete="name"
          required
          value={values.display_name}
          onChange={(e) => update({ display_name: e.target.value })}
          error={errors.display_name}
        />
        <TextField
          label="Handle"
          name="handle"
          autoComplete="username"
          autoCapitalize="none"
          spellCheck={false}
          required
          value={values.handle}
          onChange={(e) => update({ handle: e.target.value })}
          hint="3–30 letters, numbers, _ or . This is your public @name."
          error={errors.handle}
        />
        <TextField
          label="Email address"
          placeholder="you@example.com"
          name="email"
          type="email"
          autoComplete="email"
          inputMode="email"
          required
          value={values.email}
          onChange={(e) => update({ email: e.target.value })}
          error={errors.email}
        />
        <PasswordField
          label="Password"
          name="password"
          autoComplete="new-password"
          required
          value={values.password}
          onChange={(e) => update({ password: e.target.value })}
          hint={PASSWORD_HINT}
          error={errors.password}
        />
        <ConsentFields values={values} errors={errors} onChange={update} />
        <Button type="submit" disabled={submitting} className="w-full">
          {submitting ? 'Creating your account…' : 'Sign up'}
        </Button>
      </form>
      <SocialButtons />
      <p className="text-center text-sm text-slate-600">
        Already have an account? <TextLink to={`/login${query}`}>Sign in</TextLink>
      </p>
    </AuthShell>
  )
}
