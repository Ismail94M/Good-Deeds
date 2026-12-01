/**
 * M6B frontend: the Email section in notification settings, the "verify your email" banner,
 * and the verification landing page.
 */

import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { makeMe, mockApi, renderApp, signedIn } from '../../test/utils'
import type { EmailPreferences, Preferences } from './notificationsApi'

const prefs = (): Preferences => ({
  categories: [
    { id: 'about_you', label: 'About you', description: 'x', on: true, locked: false },
    { id: 'activity', label: 'Activity', description: 'x', on: true, locked: false },
    { id: 'account', label: 'Account & safety', description: 'x', on: true, locked: true },
    { id: 'reviews', label: 'Reviews', description: 'x', on: true, locked: true },
  ],
  mutes: { people: [], deeds: [] },
})

const emailPrefs = (recognitionOn = true): EmailPreferences => ({
  categories: [
    { id: 'account_safety', label: 'Account & safety', description: 'x', on: true, locked: true },
    {
      id: 'recognition',
      label: 'Recognitions & titles',
      description: 'x',
      on: recognitionOn,
      locked: false,
    },
    { id: 'reviews', label: 'Reviews', description: 'x', on: true, locked: false },
    { id: 'moderation', label: 'Moderation', description: 'x', on: true, locked: false },
  ],
})

describe('email settings', () => {
  it('shows the Email section and toggles a category', async () => {
    const api = mockApi({
      ...signedIn(makeMe()),
      'GET /notifications/preferences': { body: prefs() },
      'GET /notifications/email-preferences': { body: emailPrefs() },
      'PUT /notifications/email-preferences': { body: emailPrefs(false) },
    })
    const user = userEvent.setup()
    renderApp('/settings/notifications')

    const section = await screen.findByRole('region', { name: 'Email' })
    const recognition = within(section).getByRole('switch', { name: 'Recognitions & titles' })
    expect(recognition).toHaveAttribute('aria-checked', 'true')
    // Account & safety email is locked on.
    expect(within(section).getByRole('switch', { name: 'Account & safety' })).toBeDisabled()

    await user.click(recognition)
    await waitFor(() =>
      expect(api.calls('PUT /notifications/email-preferences')[0].body).toEqual({
        category: 'recognition',
        on: false,
      }),
    )
  })
})

describe('verify-email banner', () => {
  it('shows for an unverified member and resends', async () => {
    const api = mockApi({
      ...signedIn(makeMe({ email_verified: false })),
      'POST /users/me/email/verify/resend': { body: { requested: true } },
    })
    const user = userEvent.setup()
    renderApp('/')
    const resend = await screen.findByRole('button', { name: 'Resend email' })
    await user.click(resend)
    await waitFor(() =>
      expect(api.calls('POST /users/me/email/verify/resend')).toHaveLength(1),
    )
    expect(await screen.findByText(/Verification email sent/)).toBeInTheDocument()
  })

  it('is hidden for a verified member', async () => {
    mockApi(signedIn(makeMe({ email_verified: true })))
    renderApp('/')
    await waitFor(() => expect(screen.queryByText(/Verify your email/)).not.toBeInTheDocument())
  })
})

describe('verify-email page', () => {
  it('verifies a valid token', async () => {
    mockApi({ 'POST /auth/email/verify': { body: { verified: true } } })
    renderApp('/verify-email?token=good-token')
    expect(await screen.findByText(/your email address is verified/i)).toBeInTheDocument()
  })

  it('shows an error for an invalid token', async () => {
    mockApi({ 'POST /auth/email/verify': { body: { verified: false } } })
    renderApp('/verify-email?token=bad-token')
    expect(await screen.findByText(/invalid or has expired/i)).toBeInTheDocument()
  })

  it('handles a missing token', async () => {
    mockApi({})
    renderApp('/verify-email')
    expect(await screen.findByText(/missing its verification code/i)).toBeInTheDocument()
  })
})
