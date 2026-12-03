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
    expect(await screen.findByText('http://localhost:5173/join?ref=asha')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /copy link/i })).toBeInTheDocument()
  })
})

describe('M7B in-person invite — sign-up with an invite token', () => {
  it('shows the inviter and sends invite_token in the sign-up payload', async () => {
    const api = mockApi({
      'GET /invite/TOK123/preview': {
        status: 200,
        body: { handle: 'asha', display_name: 'Asha' },
      },
      'POST /auth/signup': { status: 202, body: { detail: 'Check your inbox.' } },
    })
    const user = userEvent.setup()
    renderApp('/invite/TOK123')

    expect(await screen.findByText(/Asha/)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Your name'), 'Dev Rao')
    await user.type(screen.getByLabelText('Handle'), 'dev')
    await user.type(screen.getByLabelText('Email address'), 'dev@example.com')
    await user.type(screen.getByLabelText('Password'), 'kindness-123')
    await user.type(screen.getByLabelText('Date of birth'), yearsAgo(25))
    await user.click(screen.getByRole('checkbox', { name: /i agree to the terms/i }))
    await user.click(screen.getByRole('checkbox', { name: /privacy notice/i }))
    await user.click(screen.getByRole('button', { name: 'Sign up' }))

    expect(await screen.findByRole('heading', { name: 'Check your email' })).toBeInTheDocument()
    const body = api.calls('POST /auth/signup')[0].body as Record<string, unknown>
    expect(body).toMatchObject({ handle: 'dev', invite_token: 'TOK123' })
    expect(body.ref).toBeUndefined()
  }, 15000)
})

describe('M7B invitations — confirm and decline', () => {
  const pending = {
    items: [
      {
        referral_id: 'r1',
        invitee: { handle: 'dev', display_name: 'Dev Rao', avatar: null },
        created_at: new Date().toISOString(),
      },
    ],
    recognition_kinds: ['helped_someone', 'other'],
  }

  it('confirms with a recognition note', async () => {
    const api = mockApi({
      ...signedIn(makeMe()),
      'POST /media/avatars/urls': { body: { items: {} } },
      'GET /me/invitations': { body: pending },
      'POST /referrals/r1/confirm': { body: { referral_id: 'r1', status: 'confirmed' } },
    })
    const user = userEvent.setup()
    renderApp('/me/invitations')

    await user.click(await screen.findByRole('button', { name: 'Confirm' }))
    await user.selectOptions(screen.getByLabelText(/how do you know them/i), 'helped_someone')
    await user.type(screen.getByLabelText(/a note to remember/i), 'Met at the clean-up')
    await user.click(screen.getByRole('button', { name: 'Submit recognition' }))

    expect(api.calls('POST /referrals/r1/confirm')[0].body).toMatchObject({
      recognition_kind: 'helped_someone',
      recognition_note: 'Met at the clean-up',
    })
  }, 15000)

  it('skip for now confirms without a note, and decline calls decline', async () => {
    const api = mockApi({
      ...signedIn(makeMe()),
      'POST /media/avatars/urls': { body: { items: {} } },
      'GET /me/invitations': { body: pending },
      'POST /referrals/r1/confirm': { body: { referral_id: 'r1', status: 'confirmed' } },
      'POST /referrals/r1/decline': { body: { referral_id: 'r1', status: 'declined' } },
    })
    const user = userEvent.setup()
    renderApp('/me/invitations')

    await user.click(await screen.findByRole('button', { name: 'Confirm' }))
    await user.click(screen.getByRole('button', { name: 'Skip for now' }))
    expect(api.calls('POST /referrals/r1/confirm')[0].body).toMatchObject({})

    await user.click(await screen.findByRole('button', { name: 'Confirm' }))
    await user.click(screen.getByRole('button', { name: /don.t recognise/i }))
    expect(api.calls('POST /referrals/r1/decline')).toHaveLength(1)
  }, 15000)
})
