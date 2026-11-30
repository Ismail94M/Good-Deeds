import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router'
import { Button, Checkbox, ErrorAlert, Loading, Page, TextLink } from '../../components/ui'
import { ApiError, errorMessage } from '../../lib/api'
import { useOnboardingGate } from '../feed/OnboardingPrompt'
import { canWebShare, copyText } from '../feed/shareHelpers'
import {
  CircleCheckIcon,
  EmptyBox,
  focusRing,
  LinkedInIcon,
  primaryButton,
  secondaryButton,
  SegmentedTabs,
} from '../feed/feedUi'
import { useToast } from '../feed/useToast'
import { MedalArt } from '../scoring/BadgeShelf'
import { badgeInfo } from '../scoring/badges'
import { CrownIcon } from '../scoring/HeroTitles'
import {
  CARD_POLL_MS,
  CARD_POLL_TIMEOUT_MS,
  showcaseApi,
  showcaseKeys,
  useCreateShare,
  useShowcaseOptions,
  type CreatedShare,
  type ShowcaseAbout,
  type ShowcaseItem,
  type ShowcaseOptions,
  type ShowcaseSelection,
  type ShowcaseShare,
} from './showcaseApi'
import {
  CREATE_ERRORS,
  deedCountText,
  FALLBACK_TEXTS,
  fillLink,
  forDisplay,
  forServer,
  POST_TEXT_MAX,
  SHOWCASE_OFF,
  SHOWCASE_SETUP_PROMPT,
  titleKey,
  TONES,
  TOO_MANY_SHARES,
  type PostTone,
} from './showcaseText'

/** How long the choices must stay still before the preview is redrawn (S2 is rate-limited). */
const PREVIEW_DEBOUNCE_MS = 400

const DEFAULT_ABOUT: ShowcaseAbout = {
  show_name: true,
  show_avatar: false,
  show_city: false,
  show_area: false,
  show_profile_link: true,
}

type Choice = { key: string; item: ShowcaseItem; label: string; art: ReactNode }

/**
 * `/me/share`: the achievement share composer (docs/M6C-DESIGN.md §3.2, D132, D136). One screen:
 * choose items (all unticked, at most `max_items`), choose what about you to show, see the live
 * preview with the "What this means" lines outsiders read, edit one of the server's suggested
 * post texts, and create the page with the consent notice on the button. Once the worker has
 * drawn the card (LinkedIn caches whatever it first sees, so we wait), copy the text and open
 * LinkedIn's share link, download the image, copy the link or use the device share menu.
 * Nothing is posted for the member.
 */
export function ShareComposerPage() {
  const gate = useOnboardingGate(SHOWCASE_SETUP_PROMPT)
  const options = useShowcaseOptions(gate.ready)
  const [params] = useSearchParams()

  if (!gate.ready) {
    return (
      <Page title="Share your achievements">
        <p className="text-slate-700">{SHOWCASE_SETUP_PROMPT}</p>
        <Button onClick={() => gate.guard(() => {})}>Finish setting up</Button>
        {gate.prompt}
      </Page>
    )
  }
  if (options.isPending) return <Loading />
  if (options.isError) {
    return (
      <Page title="Share your achievements">
        <ErrorAlert>
          {options.error instanceof ApiError && options.error.code === 'showcase_disabled'
            ? SHOWCASE_OFF
            : errorMessage(options.error)}
        </ErrorAlert>
      </Page>
    )
  }
  if (!options.data.enabled) {
    return (
      <Page title="Share your achievements">
        <p className="rounded-2xl border border-slate-200 bg-white px-4 py-6 text-center text-slate-700">
          {SHOWCASE_OFF}
        </p>
      </Page>
    )
  }
  return <Composer options={options.data} params={params} />
}

function buildChoices(options: ShowcaseOptions): Choice[] {
  const out: Choice[] = []
  if (options.verified_deeds >= 1) {
    out.push({
      key: 'deed_count',
      item: { kind: 'deed_count' },
      label: options.verified_deeds_label ?? deedCountText(options.verified_deeds),
      art: (
        <ArtTile tone="bg-emerald-50 text-emerald-700">
          <CircleCheckIcon />
        </ArtTile>
      ),
    })
  }
  if (options.tier) {
    out.push({
      key: 'tier',
      item: { kind: 'tier' },
      label: options.tier.card_label || `${options.tier.label} tier`,
      art: (
        <ArtTile tone="bg-emerald-50 text-emerald-700">
          <LeafIcon />
        </ArtTile>
      ),
    })
  }
  for (const badge of options.badges) {
    out.push({
      key: `badge:${badge.id}`,
      item: { kind: 'badge', id: badge.id },
      label: badge.card_label || badge.label,
      art: (
        <span aria-hidden className="shrink-0">
          <MedalArt info={badgeInfo(badge, badge.description)} />
        </span>
      ),
    })
  }
  for (const title of options.titles) {
    out.push({
      key: `title:${title.id}`,
      item: { kind: 'title', id: title.id },
      label: title.label,
      art: (
        <ArtTile tone="bg-amber-100 text-amber-800">
          <CrownIcon className="size-6" />
        </ArtTile>
      ),
    })
  }
  return out
}

/** The item a profile "Share" link asked for (§3.1), if the member can still share it. */
function preselected(options: ShowcaseOptions, params: URLSearchParams): Set<string> {
  const keys = new Set<string>()
  const item = params.get('item')
  if (item === 'deed_count' && options.verified_deeds >= 1) keys.add('deed_count')
  if (item === 'tier' && options.tier) keys.add('tier')
  const badge = params.get('badge')
  const badgeMatch = badge ? options.badges.find((b) => b.slug === badge) : undefined
  if (badgeMatch) keys.add(`badge:${badgeMatch.id}`)
  const title = params.get('title')
  const titleMatch = title ? options.titles.find((t) => titleKey(t) === title) : undefined
  if (titleMatch) keys.add(`title:${titleMatch.id}`)
  return keys
}

function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms)
    return () => window.clearTimeout(timer)
  }, [value, ms])
  return settled
}

/** The card is drawn and public: safe to hand the link to LinkedIn. */
function cardReady(share: ShowcaseShare): boolean {
  return (share.status === 'live' || share.status === 'changed') && Boolean(share.image_url)
}

function createErrorText(error: unknown): string {
  const friendly = error instanceof ApiError && error.code ? CREATE_ERRORS[error.code] : undefined
  if (friendly) return friendly
  return errorMessage(error)
}

function Composer({ options, params }: { options: ShowcaseOptions; params: URLSearchParams }) {
  const gate = useOnboardingGate(SHOWCASE_SETUP_PROMPT)
  const choices = useMemo(() => buildChoices(options), [options])
  const [chosen, setChosen] = useState<Set<string>>(() => preselected(options, params))
  const [about, setAbout] = useState<ShowcaseAbout>(DEFAULT_ABOUT)
  const [tone, setTone] = useState<PostTone>('humble')
  /** The member's own edits, per tone; unedited tones follow the server's suggestion. */
  const [edited, setEdited] = useState<Partial<Record<PostTone, string>>>({})
  const [created, setCreated] = useState<CreatedShare | null>(null)
  const [timedOut, setTimedOut] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const create = useCreateShare()
  const [toast, showToast] = useToast()
  const resultHeading = useRef<HTMLHeadingElement>(null)
  const textId = useId()
  const panelId = useId()
  const hintId = useId()

  const selection = useMemo<ShowcaseSelection>(
    () => ({ items: choices.filter((c) => chosen.has(c.key)).map((c) => c.item), ...about }),
    [choices, chosen, about],
  )
  const debounced = useDebounced(selection, PREVIEW_DEBOUNCE_MS)
  const preview = useQuery({
    queryKey: showcaseKeys.preview(debounced),
    queryFn: () => showcaseApi.preview(debounced),
    enabled: debounced.items.length > 0 && !created,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    retry: false,
  })
  const { handleError } = gate
  useEffect(() => {
    if (preview.error) handleError(preview.error)
  }, [preview.error, handleError])

  // After create, wait for the worker's card before offering LinkedIn (it caches the first look).
  const createdReady = created ? cardReady(created) : false
  const polled = useQuery({
    queryKey: showcaseKeys.shares,
    queryFn: showcaseApi.list,
    enabled: created !== null && !createdReady && !timedOut,
    refetchInterval: CARD_POLL_MS,
    retry: false,
  })
  const latest = created ? polled.data?.shares.find((s) => s.id === created.id) : undefined
  const share: CreatedShare | null = created && latest ? { ...created, ...latest } : created
  const ready = share ? cardReady(share) : false
  const polling = share !== null && !ready && !timedOut

  useEffect(() => {
    if (!created || ready) return
    const timer = window.setTimeout(() => setTimedOut(true), CARD_POLL_TIMEOUT_MS)
    return () => window.clearTimeout(timer)
  }, [created, ready])

  useEffect(() => {
    if (created) resultHeading.current?.focus()
  }, [created])

  if (choices.length === 0) {
    return (
      <Page title="Share your achievements">
        <EmptyBox
          icon={<CircleCheckIcon />}
          title="Nothing to share yet"
          body="Your first verified good deed gives you something to share."
          action={<TextLink to="/profile">Back to your profile</TextLink>}
        />
      </Page>
    )
  }

  const baseText = (t: PostTone) =>
    forDisplay(preview.data?.suggested_texts?.[t] ?? FALLBACK_TEXTS[t])
  const textFor = (t: PostTone) => edited[t] ?? baseText(t)

  const toggle = (key: string) =>
    setChosen((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  const setFlag = (flag: keyof ShowcaseAbout) => (event: { target: { checked: boolean } }) =>
    setAbout((current) => ({ ...current, [flag]: event.target.checked }))

  const nothingChosen = selection.items.length === 0
  const atItemLimit = chosen.size >= options.max_items
  const atShareLimit = options.active_shares >= options.max_active_shares
  const locked = created !== null

  const submit = () => {
    setCreateError(null)
    create.mutate(
      { ...selection, post_text: forServer(textFor(tone)) },
      {
        onSuccess: (made) => {
          setCreated(made)
          const filled = {} as Record<PostTone, string>
          for (const { id } of TONES) {
            const own = edited[id]
            filled[id] =
              own !== undefined
                ? fillLink(own, made.url)
                : (made.suggested_texts?.[id] ?? fillLink(baseText(id), made.url))
          }
          setEdited(filled)
        },
        onError: (error) => {
          if (!gate.handleError(error)) setCreateError(createErrorText(error))
        },
      },
    )
  }

  const copyAndOpen = async (linkedInUrl: string) => {
    // Start the copy, then open LinkedIn inside the same tap so the browser allows the new tab.
    const copying = copyText(textFor(tone))
    window.open(linkedInUrl, '_blank', 'noopener,noreferrer')
    showToast(
      (await copying)
        ? 'Text copied. Paste it into your LinkedIn post.'
        : 'Couldn’t copy the text. You can select it and copy it yourself.',
    )
  }

  const copyLink = async (url: string) => {
    showToast((await copyText(url)) ? 'Link copied' : 'Couldn’t copy the link. Please try again.')
  }

  const moreOptions = async (url: string) => {
    try {
      await navigator.share({ text: textFor(tone), url })
    } catch {
      // Cancelled by the member, or the device refused: nothing to do.
    }
  }

  const showPreview = !nothingChosen && preview.data
  const previewOff = preview.error instanceof ApiError && preview.error.code === 'showcase_disabled'

  return (
    <Page
      title="Share your achievements"
      intro="Choose what to show. Nothing is shared until you create the page, and you can switch it off at any time."
    >
      <fieldset disabled={locked} className="flex min-w-0 flex-col gap-2.5">
        <legend className="mb-2.5 font-semibold text-slate-900">Choose what to show</legend>
        <p className="text-sm text-slate-600">
          You can choose up to {options.max_items}. Only settled, verified achievements are offered.
          Points and ranks are never shared.
        </p>
        <ul className="flex flex-col gap-2">
          {choices.map((choice) => {
            const checked = chosen.has(choice.key)
            const blocked = !checked && atItemLimit
            return (
              <li key={choice.key}>
                <label
                  className={`flex min-h-12 items-center gap-3 rounded-xl border px-3 py-2 ${
                    checked
                      ? 'border-brand-700 bg-brand-50'
                      : 'border-slate-200 bg-white hover:bg-slate-50'
                  } ${locked || blocked ? 'cursor-default opacity-70' : 'cursor-pointer'}`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={blocked}
                    onChange={() => toggle(choice.key)}
                    className={`size-5 shrink-0 accent-brand-700 ${focusRing}`}
                  />
                  {choice.art}
                  <span className="min-w-0 font-medium break-words text-slate-900">
                    {choice.label}
                  </span>
                </label>
              </li>
            )
          })}
        </ul>
        {atItemLimit && !locked && (
          <p role="status" className="text-sm text-slate-700">
            That’s the most one page can show. Untick one to choose another.
          </p>
        )}
      </fieldset>

      <fieldset disabled={locked} className="flex min-w-0 flex-col gap-3">
        <legend className="mb-2.5 font-semibold text-slate-900">About you</legend>
        <Checkbox label="Your name" checked={about.show_name} onChange={setFlag('show_name')} />
        {options.has_avatar && options.allow_avatar && (
          <Checkbox
            label="Your profile photo"
            checked={about.show_avatar}
            onChange={setFlag('show_avatar')}
          />
        )}
        {options.profile.city && (
          <Checkbox
            label={`Your city (${options.profile.city})`}
            checked={about.show_city}
            onChange={setFlag('show_city')}
          />
        )}
        {options.profile.area && (
          <Checkbox
            label={`Your area (${options.profile.area})`}
            checked={about.show_area}
            onChange={setFlag('show_area')}
          />
        )}
        <Checkbox
          label="A link to your Good Deeds profile"
          checked={about.show_profile_link}
          onChange={setFlag('show_profile_link')}
        />
      </fieldset>

      <section aria-labelledby="share-preview-h" className="flex flex-col gap-2.5">
        <h2 id="share-preview-h" className="font-semibold text-slate-900">
          Preview
        </h2>
        {nothingChosen ? (
          <p className="rounded-xl border border-dashed border-slate-300 bg-white px-4 py-6 text-center text-slate-600">
            Choose at least one achievement to see a preview.
          </p>
        ) : preview.isError && !preview.data ? (
          <ErrorAlert>
            {previewOff ? SHOWCASE_OFF : 'We couldn’t make the preview. Please try again.'}
          </ErrorAlert>
        ) : !showPreview ? (
          <p role="status" className="px-4 py-6 text-center text-slate-600">
            Making your preview…
          </p>
        ) : (
          <>
            <p className="text-sm text-slate-600">This is how LinkedIn will show your link.</p>
            <figure
              aria-busy={preview.isFetching || undefined}
              className="overflow-hidden rounded-2xl border border-slate-200 bg-white"
            >
              <img
                src={preview.data.image}
                width={preview.data.image_width}
                height={preview.data.image_height}
                alt="Preview of your share card"
                className="block aspect-[1200/627] h-auto w-full bg-slate-100 object-cover"
              />
              <figcaption className="flex flex-col gap-0.5 px-3.5 py-3">
                <span className="font-semibold break-words text-slate-900">
                  {preview.data.title}
                </span>
                <span className="text-sm break-words text-slate-600">
                  {preview.data.description}
                </span>
              </figcaption>
            </figure>
            {preview.data.explanations.length > 0 && (
              <div className="flex flex-col gap-2 rounded-2xl border border-slate-200 bg-white px-4 py-3.5">
                <h3 className="font-semibold text-slate-900">What this means</h3>
                <p className="text-sm text-slate-600">
                  People who open your link read these explanations too.
                </p>
                <dl className="flex flex-col gap-2 text-sm">
                  {preview.data.explanations.map((line) => (
                    <div key={line.term}>
                      <dt className="font-semibold text-slate-900">{line.term}</dt>
                      <dd className="text-slate-700">{line.text}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            )}
          </>
        )}
      </section>

      <section aria-labelledby="share-text-h" className="flex flex-col gap-2.5">
        <h2 id="share-text-h" className="font-semibold text-slate-900">
          Suggested post text
        </h2>
        <SegmentedTabs
          label="Post text tone"
          tabs={TONES}
          value={tone}
          onChange={setTone}
          panelId={panelId}
        />
        <div id={panelId} role="tabpanel" className="flex flex-col gap-1.5">
          <label htmlFor={textId} className="text-sm font-medium text-slate-800">
            Your post text (you can change it)
          </label>
          <textarea
            id={textId}
            rows={6}
            maxLength={POST_TEXT_MAX}
            value={textFor(tone)}
            onChange={(e) => setEdited((current) => ({ ...current, [tone]: e.target.value }))}
            className="block w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-base text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-700"
          />
        </div>
        <p className="text-sm text-slate-600">
          You’ll paste this into LinkedIn yourself. You can change it, and LinkedIn will show it to
          the people you choose there.
          {!locked && ' The link is added when you create the share.'}
        </p>
      </section>

      {share ? (
        <section
          aria-label="Your share page"
          className="flex flex-col gap-2.5 rounded-2xl border border-emerald-200 bg-emerald-50 p-4"
        >
          <h2
            ref={resultHeading}
            tabIndex={-1}
            className="font-semibold text-slate-900 focus:outline-none"
          >
            {ready ? 'Your share page is ready' : 'Your share page is created'}
          </h2>
          <p className="text-sm break-all text-slate-700">{share.url}</p>
          {!ready && (
            <p role="status" className="text-sm text-slate-700">
              {timedOut
                ? 'Your card is taking longer than usual. Please check it in Shared pages a little later, before you post it on LinkedIn.'
                : 'Preparing your card… LinkedIn keeps the first picture it sees, so we’ll wait until it’s ready.'}
            </p>
          )}
          <button
            type="button"
            disabled={!ready}
            onClick={() => void copyAndOpen(share.linkedin_share_url)}
            className={`${primaryButton} gap-2`}
          >
            <LinkedInIcon />
            Copy text &amp; open LinkedIn
          </button>
          {ready && share.square_image_url ? (
            <a href={share.square_image_url} download className={secondaryButton}>
              Download image
            </a>
          ) : (
            <button type="button" disabled className={secondaryButton}>
              Download image
            </button>
          )}
          <button
            type="button"
            // Not while the card is drawn (LinkedIn caches the first look); fine after a timeout.
            disabled={polling}
            onClick={() => void copyLink(share.url)}
            className={secondaryButton}
          >
            Copy link
          </button>
          {canWebShare() && (
            <button
              type="button"
              disabled={!ready}
              onClick={() => void moreOptions(share.url)}
              className={secondaryButton}
            >
              More options
            </button>
          )}
          {ready && (
            <p className="text-sm text-slate-700">
              LinkedIn opens its own post box with your link. Paste your text there and press Post
              when you’re happy with it.
            </p>
          )}
          <Link
            to="/me/shares"
            className={`inline-flex min-h-11 items-center self-start rounded font-semibold text-brand-700 underline-offset-2 hover:text-brand-900 hover:underline ${focusRing}`}
          >
            See your shared pages
          </Link>
          {polling && <span className="sr-only">Checking your card</span>}
        </section>
      ) : (
        <section aria-label="Create your share page" className="flex flex-col gap-2.5">
          <p className="rounded-[10px] bg-slate-50 px-3 py-2.5 text-sm text-slate-700">
            This creates a public page anyone with the link can see. LinkedIn will keep its own copy
            of the preview and of your post. You can switch the page off at any time in{' '}
            <em>Profile → Shared pages</em>, but we can’t remove copies LinkedIn has already made.
          </p>
          <p className="text-sm text-slate-600">
            You have {options.active_shares} of {options.max_active_shares} shared pages live.{' '}
            <TextLink to="/me/shares">Shared pages</TextLink>
          </p>
          {atShareLimit && <ErrorAlert>{TOO_MANY_SHARES}</ErrorAlert>}
          {createError && <ErrorAlert>{createError}</ErrorAlert>}
          <button
            type="button"
            onClick={submit}
            disabled={nothingChosen || atShareLimit || create.isPending}
            aria-describedby={nothingChosen ? hintId : undefined}
            className={primaryButton}
          >
            {create.isPending ? 'Creating…' : 'Create share'}
          </button>
          {nothingChosen && (
            <p id={hintId} className="text-center text-sm text-slate-600">
              Choose at least one achievement first.
            </p>
          )}
        </section>
      )}
      {gate.prompt}
      {toast}
    </Page>
  )
}

function ArtTile({ tone, children }: { tone: string; children: ReactNode }) {
  return (
    <span
      aria-hidden
      className={`flex size-14 shrink-0 items-center justify-center rounded-full ${tone}`}
    >
      {children}
    </span>
  )
}

function LeafIcon() {
  return (
    <svg
      aria-hidden
      viewBox="0 0 24 24"
      className="size-6"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M12 21v-8M12 13c0-4 3-7 8-7 0 4-3 7-8 7zM12 15c0-3-2.5-5.5-7-5.5 0 3 2.5 5.5 7 5.5z" />
    </svg>
  )
}
