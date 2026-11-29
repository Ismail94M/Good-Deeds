import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { RouteObject } from 'react-router'
import { routes } from '../../app/routes'
import { makeMe, mockApi, NOT_ONBOARDED, renderApp, signedIn } from '../../test/utils'
import type { CreatedShare, ShowcaseOptions, ShowcasePreview, ShowcaseShare } from './showcaseApi'
import { FALLBACK_TEXTS, LINK_PLACEHOLDER, LINK_TOKEN, TOO_MANY_SHARES } from './showcaseText'

const ME = makeMe({ display_name: 'Asha Rao' })
/** The first preview waits for the debounce, and the card for the poll; room for full-suite load. */
const SLOW = { timeout: 5000 }

const BADGE_1 = '11111111-1111-4111-8111-111111111111'
const BADGE_2 = '22222222-2222-4222-8222-222222222222'
const TITLE_1 = '33333333-3333-4333-8333-333333333333'
const SHARE_ID = '44444444-4444-4444-8444-444444444444'
const SHARE_URL = 'http://localhost:5173/s/abc123'

const OPTIONS: ShowcaseOptions = {
  enabled: true,
  verified_deeds: 23,
  verified_deeds_label: '23 verified good deeds',
  tier: { slug: 'sprout', label: 'Sprout', card_label: 'Sprout tier' },
  badges: [
    {
      id: BADGE_1,
      slug: 'first_recognised',
      label: 'First recognition',
      description: 'Recognised for a verified deed',
      card_label: 'First recognition badge',
    },
    {
      id: BADGE_2,
      slug: 'kind_5',
      label: '5 deeds',
      description: 'Recognised for 5 verified deeds',
      card_label: '5 deeds badge',
    },
  ],
  titles: [
    {
      id: TITLE_1,
      label: 'Kindness Hero · Koramangala · October 2026',
      period_month: '2026-10',
      region_name: 'Koramangala',
      level: 'ward',
    },
  ],
  has_avatar: true,
  allow_avatar: false,
  profile: { handle: 'asha', display_name: 'Asha Rao', city: 'Bangalore', area: 'Koramangala' },
  max_items: 6,
  max_active_shares: 10,
  active_shares: 2,
}

const SUGGESTED = {
  humble: `Small acts of kindness add up. ${LINK_TOKEN}`,
  grateful: `Grateful to everyone I could help. ${LINK_TOKEN}`,
  inviting: `Join me in doing a little good. ${LINK_TOKEN}`,
}
const filled = (text: string) => text.replace(LINK_TOKEN, SHARE_URL)
const shown = (text: string) => text.replace(LINK_TOKEN, LINK_PLACEHOLDER)

const PREVIEW: ShowcasePreview = {
  title: 'Asha Rao’s good deeds',
  description: '23 verified good deeds on Good Deeds',
  image: 'data:image/png;base64,AAAA',
  image_width: 600,
  image_height: 314,
  items: [{ kind: 'deed_count', label: '23 verified good deeds' }],
  explanations: [
    { term: 'Verified good deeds', text: 'Each one was confirmed in person by someone else.' },
    {
      term: 'Who verifies',
      text: 'Verification is done by other people in the community, not by Good Deeds staff.',
    },
  ],
  suggested_texts: SUGGESTED,
}

function makeShare(overrides: Partial<ShowcaseShare> = {}): ShowcaseShare {
  return {
    id: SHARE_ID,
    code: 'abc123',
    url: SHARE_URL,
    status: 'live',
    created_at: '2026-11-20T06:00:00Z',
    revoked_at: null,
    switched_off_by_you: false,
    items: [
      { kind: 'deed_count', label: '23 verified good deeds' },
      { kind: 'badge', label: '5 deeds badge' },
    ],
    show_name: true,
    show_avatar: false,
    show_city: false,
    show_area: false,
    show_profile_link: true,
    view_count: 4,
    last_viewed_at: null,
    image_url: `${SHARE_URL}/card.png?v=1`,
    square_image_url: `${SHARE_URL}/card.png?v=1&size=square`,
    ...overrides,
  }
}

const RENDERING = makeShare({ status: 'rendering', image_url: null, square_image_url: null })
const CREATED: CreatedShare = {
  ...RENDERING,
  explanations: PREVIEW.explanations,
  suggested_texts: {
    humble: filled(SUGGESTED.humble),
    grateful: filled(SUGGESTED.grateful),
    inviting: filled(SUGGESTED.inviting),
  },
  linkedin_share_url: `https://www.linkedin.com/sharing/share-offsite/?url=${encodeURIComponent(SHARE_URL)}`,
}
const listOf = (...shares: ShowcaseShare[]) => ({ body: { shares, max_active_shares: 10 } })

const DEFAULT_ABOUT = {
  show_name: true,
  show_avatar: false,
  show_city: false,
  show_area: false,
  show_profile_link: true,
}

function setup(handlers: Record<string, unknown> = {}, me = ME) {
  return mockApi({
    ...signedIn(me),
    'GET /showcase/options': { body: OPTIONS },
    'POST /showcase/preview': { body: PREVIEW },
    'POST /showcase/shares': { status: 201, body: CREATED },
    // The card is drawn on the second look.
    'GET /showcase/shares': [listOf(RENDERING), listOf(makeShare())],
    ...(handlers as Record<string, never>),
  })
}

/** Call after userEvent.setup(), which installs its own clipboard. */
function stubClipboard() {
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  return writeText
}

const postText = () => screen.getByRole('textbox', { name: /Your post text/ })

describe('Share composer (/me/share)', () => {
  it('starts with nothing ticked, no preview and Create share disabled', async () => {
    const api = setup()
    renderApp('/me/share')
    const count = await screen.findByRole('checkbox', { name: '23 verified good deeds' })
    expect(count).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Sprout tier' })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'First recognition badge' })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: '5 deeds badge' })).not.toBeChecked()
    expect(
      screen.getByRole('checkbox', { name: 'Kindness Hero · Koramangala · October 2026' }),
    ).not.toBeChecked()
    // About you: name and profile link on, city and area off; no photo while allow_avatar is off.
    expect(screen.getByRole('checkbox', { name: 'Your name' })).toBeChecked()
    expect(
      screen.getByRole('checkbox', { name: 'A link to your Good Deeds profile' }),
    ).toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Your city (Bangalore)' })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Your area (Koramangala)' })).not.toBeChecked()
    expect(screen.queryByRole('checkbox', { name: 'Your profile photo' })).not.toBeInTheDocument()
    expect(screen.getByText(/You can choose up to 6\./)).toBeVisible()
    expect(screen.getByText(/You have 2 of 10 shared pages live\./)).toBeVisible()
    expect(screen.getByText('Choose at least one achievement to see a preview.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Create share' })).toBeDisabled()
    expect(api.calls('POST /showcase/preview')).toHaveLength(0)
  })

  it('previews the chosen items with the card, title, description and “What this means”', async () => {
    const api = setup()
    const user = userEvent.setup()
    renderApp('/me/share')
    await user.click(await screen.findByRole('checkbox', { name: '23 verified good deeds' }))
    const img = await screen.findByRole('img', { name: 'Preview of your share card' }, SLOW)
    expect(img).toHaveAttribute('src', PREVIEW.image)
    expect(screen.getByText(PREVIEW.title)).toBeVisible()
    expect(screen.getByText(PREVIEW.description)).toBeVisible()
    expect(screen.getByRole('heading', { name: 'What this means' })).toBeVisible()
    expect(screen.getByText('Verified good deeds')).toBeVisible()
    expect(screen.getByText(/not by Good Deeds staff/)).toBeVisible()
    expect(api.calls('POST /showcase/preview').at(-1)?.body).toEqual({
      items: [{ kind: 'deed_count' }],
      ...DEFAULT_ABOUT,
    })
    // The server's suggested text, with {link} shown as a placeholder.
    expect(postText()).toHaveValue(shown(SUGGESTED.humble))

    await user.click(screen.getByRole('checkbox', { name: '5 deeds badge' }))
    await user.click(screen.getByRole('checkbox', { name: 'Your city (Bangalore)' }))
    await waitFor(
      () =>
        expect(api.calls('POST /showcase/preview').at(-1)?.body).toEqual({
          items: [{ kind: 'deed_count' }, { kind: 'badge', id: BADGE_2 }],
          ...DEFAULT_ABOUT,
          show_city: true,
        }),
      SLOW,
    )
  })

  it('offers the photo only when the member has one and config allows it, off by default', async () => {
    const api = setup({ 'GET /showcase/options': { body: { ...OPTIONS, allow_avatar: true } } })
    const user = userEvent.setup()
    renderApp('/me/share')
    const photo = await screen.findByRole('checkbox', { name: 'Your profile photo' })
    expect(photo).not.toBeChecked()
    await user.click(photo)
    await user.click(screen.getByRole('checkbox', { name: 'Sprout tier' }))
    await waitFor(
      () =>
        expect(api.calls('POST /showcase/preview').at(-1)?.body).toEqual({
          items: [{ kind: 'tier' }],
          ...DEFAULT_ABOUT,
          show_avatar: true,
        }),
      SLOW,
    )
  })

  it('stops at max_items', async () => {
    setup({ 'GET /showcase/options': { body: { ...OPTIONS, max_items: 2 } } })
    const user = userEvent.setup()
    renderApp('/me/share')
    await user.click(await screen.findByRole('checkbox', { name: '23 verified good deeds' }))
    await user.click(screen.getByRole('checkbox', { name: 'Sprout tier' }))
    expect(screen.getByRole('checkbox', { name: '5 deeds badge' })).toBeDisabled()
    expect(screen.getByText(/That’s the most one page can show/)).toBeVisible()
    await user.click(screen.getByRole('checkbox', { name: 'Sprout tier' }))
    expect(screen.getByRole('checkbox', { name: '5 deeds badge' })).toBeEnabled()
  })

  it('blocks a new share at max_active_shares', async () => {
    setup({ 'GET /showcase/options': { body: { ...OPTIONS, active_shares: 10 } } })
    renderApp('/me/share?item=tier')
    expect(await screen.findByRole('alert')).toHaveTextContent(TOO_MANY_SHARES)
    expect(screen.getByRole('button', { name: 'Create share' })).toBeDisabled()
  })

  it('has three editable tones, with our own copy only as a fallback', async () => {
    setup({
      'POST /showcase/preview': { body: { ...PREVIEW, suggested_texts: undefined } },
    })
    const user = userEvent.setup()
    renderApp('/me/share?item=deed_count')
    expect(await screen.findByRole('tab', { name: 'Humble' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(postText()).toHaveValue(shown(FALLBACK_TEXTS.humble))
    await user.click(screen.getByRole('tab', { name: 'Grateful' }))
    expect(postText()).toHaveValue(shown(FALLBACK_TEXTS.grateful))
    await user.click(screen.getByRole('tab', { name: 'Invite others' }))
    expect(postText()).toHaveValue(shown(FALLBACK_TEXTS.inviting))
    await user.clear(postText())
    await user.type(postText(), 'My own words')
    expect(postText()).toHaveValue('My own words')
    expect(
      screen.getByText(/You’ll paste this into LinkedIn yourself\. You can change it/),
    ).toBeVisible()
    // Kindness, not competition (§3.5): no points, ranks or "certified" in the fallback copy.
    for (const text of Object.values(FALLBACK_TEXTS)) {
      expect(text).not.toMatch(/point|rank|certif|top \d|#\d/i)
      expect(text).toContain(LINK_TOKEN)
    }
  })

  it('creates the share, waits for the card, then copies the text and opens LinkedIn', async () => {
    const api = setup()
    const user = userEvent.setup()
    const writeText = stubClipboard()
    const open = vi.spyOn(window, 'open').mockReturnValue(null)
    renderApp('/me/share?badge=kind_5')
    expect(await screen.findByRole('checkbox', { name: '5 deeds badge' })).toBeChecked()
    expect(
      screen.getByText(/This creates a public page anyone with the link can see\./),
    ).toHaveTextContent(
      'LinkedIn will keep its own copy of the preview and of your post. You can switch the page off at any time in Profile → Shared pages, but we can’t remove copies LinkedIn has already made.',
    )
    await screen.findByRole('img', { name: 'Preview of your share card' }, SLOW)
    await user.click(screen.getByRole('button', { name: 'Create share' }))
    await waitFor(() => expect(api.calls('POST /showcase/shares')).toHaveLength(1))
    expect(api.calls('POST /showcase/shares')[0].body).toEqual({
      items: [{ kind: 'badge', id: BADGE_2 }],
      ...DEFAULT_ABOUT,
      post_text: SUGGESTED.humble,
      consent: true,
    })

    const result = await screen.findByRole('region', { name: 'Your share page' })
    expect(within(result).getByText(SHARE_URL)).toBeVisible()
    // The worker is still drawing the card: LinkedIn mustn't see the page yet.
    expect(within(result).getByText(/Preparing your card…/)).toBeVisible()
    expect(within(result).getByRole('button', { name: 'Copy text & open LinkedIn' })).toBeDisabled()
    expect(within(result).getByRole('button', { name: 'Download image' })).toBeDisabled()
    expect(within(result).getByRole('button', { name: 'Copy link' })).toBeDisabled()
    // The selection is frozen once the page exists (D127), and the text has the real link.
    expect(screen.getByRole('checkbox', { name: '5 deeds badge' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Create share' })).not.toBeInTheDocument()
    expect(postText()).toHaveValue(filled(SUGGESTED.humble))

    const openLinkedIn = await within(result).findByRole(
      'button',
      { name: 'Copy text & open LinkedIn' },
      SLOW,
    )
    await waitFor(() => expect(openLinkedIn).toBeEnabled(), SLOW)
    expect(within(result).getByRole('heading', { name: 'Your share page is ready' })).toBeVisible()
    expect(within(result).queryByText(/Preparing your card…/)).not.toBeInTheDocument()
    expect(api.calls('GET /showcase/shares').length).toBeGreaterThanOrEqual(2)

    await user.click(openLinkedIn)
    expect(writeText).toHaveBeenCalledWith(filled(SUGGESTED.humble))
    expect(open).toHaveBeenCalledWith(CREATED.linkedin_share_url, '_blank', 'noopener,noreferrer')
    expect(writeText.mock.invocationCallOrder[0]).toBeLessThan(open.mock.invocationCallOrder[0])
    expect(await screen.findByText('Text copied. Paste it into your LinkedIn post.')).toBeVisible()

    const download = within(result).getByRole('link', { name: 'Download image' })
    expect(download).toHaveAttribute('href', `${SHARE_URL}/card.png?v=1&size=square`)
    expect(download).toHaveAttribute('download')

    const copyLinkButton = within(result).getByRole('button', { name: 'Copy link' })
    expect(copyLinkButton).toBeEnabled()
    await user.click(copyLinkButton)
    expect(writeText).toHaveBeenLastCalledWith(SHARE_URL)
    expect(within(result).getByRole('link', { name: 'See your shared pages' })).toHaveAttribute(
      'href',
      '/me/shares',
    )
  })

  it('sends the member’s own text and fills in the link after create', async () => {
    const api = setup({ 'GET /showcase/shares': listOf(makeShare()) })
    const user = userEvent.setup()
    renderApp('/me/share?item=deed_count')
    await screen.findByRole('img', { name: 'Preview of your share card' }, SLOW)
    await user.clear(postText())
    await user.type(postText(), `My words ${LINK_PLACEHOLDER.replace('[', '[[')}`)
    expect(postText()).toHaveValue(`My words ${LINK_PLACEHOLDER}`)
    await user.click(screen.getByRole('button', { name: 'Create share' }))
    await waitFor(() => expect(api.calls('POST /showcase/shares')).toHaveLength(1))
    expect(api.calls('POST /showcase/shares')[0].body).toMatchObject({
      post_text: `My words ${LINK_TOKEN}`,
    })
    await waitFor(() => expect(postText()).toHaveValue(`My words ${SHARE_URL}`))
  })

  it('says so gently when the card takes too long', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    setup({ 'GET /showcase/shares': listOf(RENDERING) })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    renderApp('/me/share?item=tier')
    await user.click(await screen.findByRole('button', { name: 'Create share' }, SLOW))
    const result = await screen.findByRole('region', { name: 'Your share page' })
    expect(within(result).getByText(/Preparing your card…/)).toBeVisible()
    expect(within(result).getByRole('button', { name: 'Copy link' })).toBeDisabled()
    await act(async () => {
      vi.advanceTimersByTime(41_000)
    })
    expect(within(result).getByText(/taking longer than usual/)).toBeVisible()
    // After a timeout the member may still copy the link and try later.
    expect(within(result).getByRole('button', { name: 'Copy link' })).toBeEnabled()
    expect(within(result).getByRole('link', { name: 'See your shared pages' })).toBeVisible()
    expect(within(result).getByRole('button', { name: 'Copy text & open LinkedIn' })).toBeDisabled()
  })

  it('offers More options through the device share menu once the card is ready', async () => {
    const shareFn = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'share', { value: shareFn, configurable: true })
    try {
      setup({ 'POST /showcase/shares': { status: 201, body: { ...CREATED, ...makeShare() } } })
      const user = userEvent.setup()
      renderApp('/me/share?item=deed_count')
      await screen.findByRole('img', { name: 'Preview of your share card' }, SLOW)
      await user.click(screen.getByRole('button', { name: 'Create share' }))
      const result = await screen.findByRole('region', { name: 'Your share page' })
      await user.click(within(result).getByRole('button', { name: 'More options' }))
      expect(shareFn).toHaveBeenCalledWith({ text: filled(SUGGESTED.humble), url: SHARE_URL })
    } finally {
      // @ts-expect-error: remove the stub again
      delete navigator.share
    }
  })

  it('pre-selects a title from its profile Share link', async () => {
    setup()
    renderApp(`/me/share?title=${encodeURIComponent('ward|2026-10|Koramangala')}`)
    expect(
      await screen.findByRole('checkbox', { name: 'Kindness Hero · Koramangala · October 2026' }),
    ).toBeChecked()
    expect(screen.getByRole('checkbox', { name: '5 deeds badge' })).not.toBeChecked()
  })

  it.each([
    ['too_many_shares', 409, TOO_MANY_SHARES],
    ['item_not_shareable', 409, 'Something you picked can’t be shared any more.'],
    ['showcase_disabled', 403, 'Sharing is switched off for now.'],
  ])('explains a %s error in plain words', async (code, status, text) => {
    setup({ 'POST /showcase/shares': { status, body: { detail: 'Server words.', code } } })
    const user = userEvent.setup()
    renderApp('/me/share?item=tier')
    await user.click(await screen.findByRole('button', { name: 'Create share' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(screen.getByRole('button', { name: 'Create share' })).toBeEnabled()
  })

  it('shows a neutral notice when sharing is switched off', async () => {
    const api = setup({ 'GET /showcase/options': { body: { ...OPTIONS, enabled: false } } })
    renderApp('/me/share')
    expect(await screen.findByText('Sharing is switched off for now.')).toBeVisible()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(api.calls('POST /showcase/preview')).toHaveLength(0)
  })

  it('shows an empty state when there is nothing to share yet', async () => {
    setup({
      'GET /showcase/options': {
        body: {
          ...OPTIONS,
          verified_deeds: 0,
          verified_deeds_label: null,
          tier: null,
          badges: [],
          titles: [],
        },
      },
    })
    renderApp('/me/share')
    expect(await screen.findByRole('heading', { name: 'Nothing to share yet' })).toBeVisible()
  })

  it('asks a member who hasn’t finished setup to finish it first', async () => {
    const api = setup({}, makeMe({ onboarding: NOT_ONBOARDED }))
    const user = userEvent.setup()
    renderApp('/me/share')
    expect(
      await screen.findByText(
        'Finish setting up your account (verify your phone) to share your achievements.',
      ),
    ).toBeVisible()
    expect(api.calls('GET /showcase/options')).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: 'Finish setting up' }))
    const dialog = screen.getByRole('dialog', { name: 'Finish setting up' })
    expect(within(dialog).getByRole('button', { name: 'Not now' })).toBeVisible()
  })
})

// ----------------------------------------------------------------- shared pages

describe('Shared pages (/me/shares)', () => {
  it('lists each share with its status, contents, date and views', async () => {
    setup({
      'GET /showcase/shares': listOf(
        makeShare(),
        makeShare({
          id: 'sh2',
          url: 'http://localhost:5173/s/def',
          created_at: '2026-11-10T06:00:00Z',
          status: 'changed',
          items: [{ kind: 'tier', label: 'Sprout tier' }],
          view_count: 1,
        }),
        makeShare({ id: 'sh3', created_at: '2026-11-25T06:00:00Z', status: 'rendering' }),
        makeShare({
          id: 'sh4',
          created_at: '2026-11-01T06:00:00Z',
          status: 'switched_off',
          switched_off_by_you: true,
          view_count: 0,
        }),
        makeShare({
          id: 'sh5',
          created_at: '2026-10-01T06:00:00Z',
          status: 'switched_off',
          switched_off_by_you: false,
          view_count: 9,
        }),
      ),
    })
    renderApp('/me/shares')
    const live = await screen.findByRole('listitem', { name: 'Shared page from 20 Nov 2026' })
    expect(screen.getByText('3 of 10 shared pages live.')).toBeVisible()
    expect(within(live).getByText('Live')).toBeVisible()
    expect(within(live).getByText('Created 20 Nov 2026 · 4 views')).toBeVisible()
    expect(within(live).getByText('5 deeds badge')).toBeVisible()
    expect(within(live).getByRole('link', { name: 'Open' })).toHaveAttribute('href', SHARE_URL)

    const changed = screen.getByRole('listitem', { name: 'Shared page from 10 Nov 2026' })
    expect(within(changed).getByText('Changed')).toBeVisible()
    expect(within(changed).getByText('Some items are no longer shown.')).toBeVisible()
    expect(within(changed).getByText(/1 view$/)).toBeVisible()

    const rendering = screen.getByRole('listitem', { name: 'Shared page from 25 Nov 2026' })
    expect(within(rendering).getByText('Preparing…')).toBeVisible()

    const mine = screen.getByRole('listitem', { name: 'Shared page from 1 Nov 2026' })
    expect(within(mine).getByText('Switched off')).toBeVisible()
    expect(within(mine).queryByRole('button', { name: 'Switch off' })).not.toBeInTheDocument()
    expect(within(mine).queryByRole('link', { name: 'Open' })).not.toBeInTheDocument()

    // Switched off for another reason: neutral, no reason and no list (Q93).
    const other = screen.getByRole('listitem', { name: 'Shared page from 1 Oct 2026' })
    expect(within(other).getByText('No longer available')).toBeVisible()
    expect(within(other).queryByText('Switched off')).not.toBeInTheDocument()
    expect(within(other).queryByText('5 deeds badge')).not.toBeInTheDocument()
    expect(within(other).queryByRole('button', { name: 'Switch off' })).not.toBeInTheDocument()
  })

  it('switches a page off after confirming', async () => {
    const api = setup({
      'GET /showcase/shares': [
        listOf(makeShare()),
        listOf(makeShare({ status: 'switched_off', switched_off_by_you: true })),
      ],
      [`POST /showcase/shares/${SHARE_ID}/revoke`]: {
        body: makeShare({ status: 'switched_off', switched_off_by_you: true }),
      },
    })
    const revokeKey = `POST /showcase/shares/${SHARE_ID}/revoke`
    const user = userEvent.setup()
    renderApp('/me/shares')
    const row = await screen.findByRole('listitem', { name: 'Shared page from 20 Nov 2026' })
    await user.click(within(row).getByRole('button', { name: 'Switch off' }))
    const dialog = screen.getByRole('dialog', { name: 'Switch off this page?' })
    expect(dialog).toHaveTextContent('This page is no longer available')
    // The safe choice is focused; keeping it on does nothing.
    expect(within(dialog).getByRole('button', { name: 'Keep it on' })).toHaveFocus()
    await user.click(within(dialog).getByRole('button', { name: 'Keep it on' }))
    expect(api.calls(revokeKey)).toHaveLength(0)

    await user.click(within(row).getByRole('button', { name: 'Switch off' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Switch off' }))
    await waitFor(() => expect(api.calls(revokeKey)).toHaveLength(1))
    expect(await screen.findByText('Switched off')).toBeVisible()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByText('Page switched off')).toBeVisible()
  })

  it('shows an empty state linking to the composer', async () => {
    setup({ 'GET /showcase/shares': listOf() })
    renderApp('/me/shares')
    expect(await screen.findByRole('heading', { name: 'No shared pages yet' })).toBeVisible()
    expect(screen.getByRole('link', { name: 'Share your achievements' })).toHaveAttribute(
      'href',
      '/me/share',
    )
  })
})

// ----------------------------------------------------------------- profile entry points

const MY_SCORING = {
  tier: { slug: 'sprout', label: 'Sprout' },
  badges_total: 2,
  titles_total: 2,
  badges: [
    { slug: 'first_recognised', label: 'First recognition' },
    { slug: 'kind_5', label: '5 deeds' },
  ],
  titles: [
    {
      label: 'Kindness Hero · Koramangala · October 2026',
      period_month: '2026-10',
      region_name: 'Koramangala',
      place: 1,
      level: 'ward',
    },
    // A rank title: S1 never offers it (Q102), so it gets no Share link.
    {
      label: 'Top 3 in Bangalore · September 2026',
      period_month: '2026-09',
      region_name: 'Bangalore',
      place: 2,
      level: 'city',
    },
  ],
  total_points: 124,
  doer_points: 100,
  reporter_points: 24,
  provisional_points: 0,
  boards: [],
  reporter_today: { used: 0, cap: 10 },
}

function profileSetup(me = ME) {
  return setup(
    {
      'GET /users/asha/deed-counts': { body: { verified: 23 } },
      'GET /me/self-logs': { body: { items: [], next_cursor: null, total: 2 } },
      'GET /scoring/me': { body: MY_SCORING },
    },
    me,
  )
}

describe('Profile: share entry points', () => {
  it('links the badges, shareable titles, deed count and Shared pages to the composer', async () => {
    profileSetup()
    const user = userEvent.setup()
    const { router } = renderApp('/profile')
    expect(await screen.findByRole('link', { name: 'Share 5 deeds' })).toHaveAttribute(
      'href',
      '/me/share?badge=kind_5',
    )
    expect(
      await screen.findByRole('link', { name: 'Share Kindness Hero · Koramangala · October 2026' }),
    ).toHaveAttribute('href', `/me/share?title=${encodeURIComponent('ward|2026-10|Koramangala')}`)
    expect(
      screen.queryByRole('link', { name: 'Share Top 3 in Bangalore · September 2026' }),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Share your verified deeds' })).toHaveAttribute(
      'href',
      '/me/share?item=deed_count',
    )
    const activity = screen.getByRole('region', { name: 'Your activity' })
    expect(within(activity).getByRole('link', { name: /^Shared pages/ })).toHaveAttribute(
      'href',
      '/me/shares',
    )
    await user.click(screen.getByRole('button', { name: 'Share your achievements' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/me/share'))
  })

  it('shows the setup prompt instead of the composer before onboarding', async () => {
    const api = profileSetup(makeMe({ display_name: 'Asha Rao', onboarding: NOT_ONBOARDED }))
    const user = userEvent.setup()
    const { router } = renderApp('/profile')
    await user.click(await screen.findByRole('button', { name: 'Share your achievements' }))
    const dialog = screen.getByRole('dialog', { name: 'Finish setting up' })
    expect(dialog).toHaveTextContent('to share your achievements')
    expect(router.state.location.pathname).toBe('/profile')
    expect(api.calls('GET /showcase/options')).toHaveLength(0)
  })
})

// ----------------------------------------------------------------- routes

function paths(list: RouteObject[]): string[] {
  return list.flatMap((r) => [...(r.path ? [r.path] : []), ...paths(r.children ?? [])])
}

describe('M6C routes', () => {
  it('has the composer and Shared pages, and nothing under /s/ (served by the API)', () => {
    const all = paths(routes)
    expect(all).toContain('/me/share')
    expect(all).toContain('/me/shares')
    expect(all.filter((p) => p === '/s' || p.startsWith('/s/'))).toEqual([])
  })

  it('needs a signed-in member for both pages', async () => {
    mockApi()
    const { router } = renderApp('/me/shares')
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
  })
})
