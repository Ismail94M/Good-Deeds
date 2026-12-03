import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { makeMe, mockApi, renderApp, signedIn } from '../../test/utils'

function yearsAgo(years: number): string {
  const d = new Date()
  d.setFullYear(d.getFullYear() - years)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

describe('M7A referral — sign-up with a ref', () => {
  it('shows who invited you and sends ref in the sign-up payload', async () => {
    const api = mockApi({
      'GET /referrals/preview': { status: 200, body: { handle: 'alice', display_name: 'Alice' } },
      'POST /auth/signup': { status: 202, body: { detail: 'Check your inbox.' } },
    })
    const user = userEvent.setup()
    renderApp('/signup?ref=alice')

    expect(await screen.findByText(/Alice/)).toBeInTheDocument()
    expect(screen.getByText(/invited you to Good Deeds/i)).toBeInTheDocument()

    await user.type(screen.getByLabelText('Your name'), 'Bob Kumar')
    await user.type(screen.getByLabelText('Handle'), 'bob')
    await user.type(screen.getByLabelText('Email address'), 'bob@example.com')
    await user.type(screen.getByLabelText('Password'), 'kindness-123')
    await user.type(screen.getByLabelText('Date of birth'), yearsAgo(25))
    await user.click(screen.getByRole('checkbox', { name: /i agree to the terms/i }))
    await user.click(screen.getByRole('checkbox', { name: /privacy notice/i }))
    await user.click(screen.getByRole('button', { name: 'Sign up' }))

    expect(await screen.findByRole('heading', { name: 'Check your email' })).toBeInTheDocument()
    expect(api.calls('POST /auth/signup')[0].body).toMatchObject({ handle: 'bob', ref: 'alice' })
  }, 15000)

  it('no banner and no ref without a ref param', async () => {
    mockApi({ 'POST /auth/signup': { status: 202, body: { detail: 'ok' } } })
    renderApp('/signup')
    expect(await screen.findByLabelText('Your name')).toBeInTheDocument()
    expect(screen.queryByText(/invited you to Good Deeds/i)).not.toBeInTheDocument()
  })
})

describe('M7A referral — invite page', () => {
  it('shows my shareable invite link', async () => {
    mockApi({
      ...signedIn(makeMe()),
      'GET /users/me/referral': {
        status: 200,
        body: { code: 'asha', url: 'http://localhost:5173/join?ref=asha' },
      },
    })
    renderApp('/invite')

    expect(await screen.findByRole('heading', { name: 'Invite a friend' })).toBeInTheDocument()
    expect(
      await screen.findByText('http://localhost:5173/join?ref=asha'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /copy link/i })).toBeInTheDocument()
  })
})
