# M6C LinkedIn Sharing & Achievement Showcase: design proposal

**Status:** Revision 2 (2026-11-29). **All questions Q98–Q110 answered by the PO** (decision log in §12). **Approved for build by the PO on 2026-11-29**, with D136 added at the PO's request (explaining the terms to outsiders). Scope: **C1 + C2** (Q98).
**PO direction (2026-11-28):** M6C is no longer monthly challenges. It becomes **LinkedIn Integration & Good Deeds Achievement Sharing**. The goal is to let members show their verified good deeds, achievements, badges and rankings on LinkedIn.
- LinkedIn must be optional.
- Nothing is published without explicit consent.
- Verification, points, rankings and fraud prevention must not be weakened.
- We must not assume LinkedIn lets apps edit profiles.
- We must check the official API rules before proposing an implementation.

Monthly challenges stay parked in `docs/M6-DESIGN.md` §13. M6A (merged) and the M6B outline (`docs/M6-DESIGN.md` §12) are unchanged.

**Baseline:** `main` at d0d99b9 (M1–M6A merged, migrations up to 0034).
**Numbering:** decisions continue from D126 and questions from Q98.
**PRD hook:** PRD "Future features": *"Professional recognition / LinkedIn: account linking, shareable achievements, certificates, public verified portfolio, recruiter verification links. Only with explicit opt-in and within LinkedIn API policies. Scores are never used as a hiring score."*

---

## 1. What LinkedIn actually allows (research, 2026-11-28)

Sources are listed in §14. "Confirmed" means stated in LinkedIn or Microsoft Learn documentation. "Unconfirmed" means it comes from third parties or our own observation and must be tested.

| # | Capability | What we found | Status |
|---|---|---|---|
| L1 | **Share link** (`https://www.linkedin.com/sharing/share-offsite/?url=…`) | A plain link that opens LinkedIn's own post composer with our URL attached. No developer app, no OAuth and no API agreement. The member writes and posts the text themselves. Only the `url` parameter is supported: **text cannot be pre-filled**. An undocumented `feed/?shareActive=true&text=` pattern exists, but it is not documented by LinkedIn, so we don't rely on it. | Mostly confirmed (url-only from several sources; no official page found) |
| L2 | **Link preview** (what LinkedIn shows for our URL) | LinkedIn reads Open Graph tags from the page HTML: `og:title`, `og:image`, `og:description` and `og:url` are required. The image should be **at least 1200 × 627 px** at a 1.91:1 ratio and at most 5 MB. Images narrower than 401 px show as small thumbnails. LinkedIn's crawler does **not** run JavaScript, so tags written by our React app are invisible to it. LinkedIn keeps its own cached copy of the preview. | Confirmed (LinkedIn help a521928); cache behaviour unconfirmed |
| L3 | **Post on the member's behalf** ("Share on LinkedIn" product, scope `w_member_social`) | A self-serve product in the LinkedIn Developer Portal. The current endpoint is `POST /rest/posts` with the `LinkedIn-Version: YYYYMM` and `X-Restli-Protocol-Version: 2.0.0` headers; the older `ugcPosts` API is being replaced. Images go through the Images API first (`initializeUpload` → upload → image URN). The Posts API does **not** read the link preview for us: an article post must send its own title, description and thumbnail. Visibility can be `PUBLIC`, and `CONNECTIONS` exists on the older API. Rate limits: 150 calls per member per day, and 100,000 per app per day. | Confirmed |
| L4 | **Tokens** | Member access tokens last **60 days**. **Refresh tokens are only for approved Marketing Developer Platform partners**, so a self-serve app must ask the member to sign in to LinkedIn again every 60 days. Members can revoke access at any time, and LinkedIn can revoke tokens. | Confirmed |
| L5 | **API Terms of Use** (rev. 2022-12-13) | **Self-serve eligibility:**<br>• an app expected to have more than **100,000 lifetime users** is not eligible;<br>• the app must not rely on the API as a fundamental part of the business;<br>• the app must not use the content for advertising.<br>**Posting:**<br>• **"Use the Content or the APIs to automate posting on the LinkedIn Services" is forbidden**;<br>• pre-filled text needs a **clear and prominent notice** and must be **editable**.<br>**Consent and data:**<br>• we must get legally valid consent before sign-in, and again when the token expires;<br>• we must delete LinkedIn content on request;<br>• LinkedIn branding may be used only inside the app. | Confirmed (Terms; later sections only summarised) |
| L6 | **Edit the member's profile** (Profile Edit API: certifications, positions and so on) | It exists, but *"the use of this API is restricted to those developers approved by LinkedIn"*. This is a vetted partner programme that a small app should not expect to join. **We assume we cannot write to profiles.** | Confirmed (restricted) |
| L7 | **"Add to Profile" link for certifications** | A plain link (`linkedin.com/profile/add?startTask=CERTIFICATION_NAME&name=…&organizationId|organizationName=…&issueYear=…&issueMonth=…&certUrl=…&certId=…`). It opens LinkedIn's own *Licenses & certifications* form for the member to review and save. It is **free and needs no approval** for a provider with a LinkedIn Page; without one, `organizationName` is used and no logo shows. It is meant for **certifications and degrees**, and only adds to that one section. Third parties report that the fields may no longer fill in automatically. The official microsite refused our automated fetch (403). | Partly confirmed |
| L8 | **Sign in with LinkedIn** (OIDC: `openid`, `profile`, `email`) | Self-serve. LinkedIn says it *"does not verify user identities and should not be marketed as such."* | Confirmed |

**What this means for the design:**
1. The safe, policy-compliant core is the share link (L1), a good link preview (L2), and copy-paste post text. None of these need a LinkedIn developer app, OAuth or stored tokens, and the member is always the one who presses "Post" on LinkedIn.
2. Direct posting (L3) is possible but costly:
   - it needs a LinkedIn developer app, a company Page, a public HTTPS callback and stored secrets;
   - members must sign in again every 60 days (L4);
   - we take on terms obligations (L5);
   - it adds little: it would mainly let us post the text and image together.
3. Profile editing (L6) is out of reach. "Add to Profile" (L7) is a reach because Good Deeds is not a certification body (Q104).
4. **The biggest dependency is not LinkedIn, it's hosting.** LinkedIn can only preview a page it can reach on the public internet. We run locally today; production hosting is in the M6B scope. M6C can be built and tested locally through a tunnel, but members get real value only once Good Deeds is publicly hosted (Q99).

---

## 2. Decisions (proposed)

### 2.0 Principles

1. **Member-initiated only.** We never post, schedule or remind anyone to post. Every share starts with a tap by the member and ends with the member pressing "Post" on LinkedIn (L5 "no automated posting").
2. **Opt-in, item by item.** Nothing is shared by default. The member picks each item (badge, title, deed count and so on) and each piece of personal information (name, photo, city), sees a preview, and confirms.
3. **Only settled, verified facts.** A share card shows only facts that are final and still valid: verified-deed counts, awarded and not revoked badges, and titles from finalised months. It never shows live points, pending deeds or anything under review.
4. **Revocable on our side, honest about LinkedIn's copy.** The member can switch off a share at any time, and its page then says "no longer available". Before sharing, we tell the member plainly that LinkedIn keeps its own copy of the preview and of anything they post, and that we can't delete those.
5. **Celebrate kindness, not compete.** The wording is about kindness, not scores. No points and no ranks (Q102). The PRD says scores are never a hiring score, so the card never says "certified", "background-checked" or anything a recruiter could read as a credential.
6. **No beneficiary or deed photos.** Share cards never include deed photos, descriptions, other members, places or times. They carry only the member's own achievements (deeds can still be shared one by one through the existing deed share sheet, with its generic preview).

### 2.1 Architecture decisions

| # | Decision | Why |
|---|---|---|
| D126 | **New module `showcase`.** It owns share cards (`showcase_shares`), card images and the public share page. It imports `identity.service`, `scoring.service` and `deeds.service`; it never imports `feed`, `media` internals or `fraud`. Registry order: `…, "notifications", "showcase"`. | One owner for an opt-in, revocable public surface. Scoring stays the source of truth. |
| D127 | **A share is a frozen selection, re-checked live.** On creation we store *which* items the member chose and the values at that moment. Every view of the share page re-checks each item against scoring and identity: a revoked badge or title, a lowered tier or a fallen count is dropped or lowered, never raised. If nothing valid is left, or the account is no longer active, the page shows "This page is no longer available". **SEC6C-L4:** a view never changes the share (only the owner-only view count). Switching off happens in the handlers, the 10-minute sweep and the owner's list: a withdrawn award (`award_withdrawn`) or nothing valid left (`nothing_valid`). A **suspended or blocked** account only makes the page and image neutral while it lasts; once the account is active again the share is live again (re-checked as usual). Only account deletion (anonymisation) switches shares off (`account_inactive`). Only first-place titles are shareable (SEC6C-L7). | Shares can never show more than is true now (principle 3), and a fraud reversal takes effect at once (§9). |
| D128 | **Server-rendered share page for previews.** `GET /s/{code}` is served by the API, not the React app. It returns a small HTML page with that share's `og:*` tags and the visible card, plus a "See on Good Deeds" link to `/u/{handle}`. Vite (dev) and the production proxy route `/s/*` to the API. | LinkedIn's crawler doesn't run JavaScript (L2). This is the one place where rich, member-chosen previews are allowed (Q100), so the deed pages keep Q40's generic preview. |
| D129 | **Card images are generated on the server by the worker with Pillow.** Two sizes: **1200 × 627 PNG** for the LinkedIn preview (`og:image`) and **1080 × 1080 PNG** for "Download image" (a member can attach it to a LinkedIn post themselves). Fonts: bundle Inter (SIL Open Font Licence) in the backend image. The images go in storage under `showcase/` and are served through a stable API URL `GET /s/{code}/card.png`, not a signed URL that expires. They are regenerated when the share changes, and replaced by a neutral Good Deeds image when the share is switched off or becomes unavailable. **Caching (SEC6C-L8):** a live card is served `Cache-Control: public, max-age=300` (`card_cache_seconds`, at most 300), the neutral image `max-age=60`, so shared caches stop serving a switched-off card within minutes. When a CDN is added (M6B), purge `/s/{code}*` on revoke. A render that fails backs off and, after `render_max_attempts`, switches the share off as `render_failed` (SEC6C-L1). Fonts as built: Inter plus Noto Sans for seven Indian scripts (Q110). | The preview needs a fixed, public image URL. Server-side drawing gives the same result on every device. Inter is already the app's font. |
| D130 | **Share codes are random and unguessable** (16+ bytes, URL-safe), are not the member's handle, and can be revoked. One member can have at most `max_active_shares` (default 10). | Revoking a share kills its link. A guessable code would let people find shares. |
| D131 | **LinkedIn in the existing deed share sheet.** Add a "LinkedIn" target next to WhatsApp, Copy link and More, using the share link (L1) with the public deed URL. The deed preview stays generic (Q40). `ShareTarget` gains `linkedin` (a migration adds the enum value). | Cheap, consistent, and needs no new consent: it's the same public deed link. |
| D132 | **Suggested post text is copy-paste.** The composer shows editable suggested text: a first-person, kindness-focused message with the share link. One tap copies it, then opens LinkedIn's composer (L1). The notice reads: "You'll paste this into LinkedIn yourself. You can change it, and LinkedIn will show it to the people you choose there." | LinkedIn's share link can't pre-fill text (L1). Copy-paste keeps the member in control (L5). |
| D133 | **No direct posting, OAuth or token storage in the first build.** Direct posting (L3) is a separate, optional later phase (§8, phase C3), only if the PO wants it after C1 (Q103). | It needs external accounts, public hosting, 60-day re-sign-in and terms obligations, for little extra value. |
| D135 | **Revocation and image lifecycle (Q107).** Live card images are stored under `showcase/live/{share_id}/{card_version}-{og|square}.png` and served only through S7. When a share is switched off, for any reason, the images are moved at once to `showcase/held/{share_id}/…`, with no public route. S6 and S7 then serve only the neutral page and the neutral image, keyed off `revoked_at`, so nothing about the earlier selection is ever returned. A daily purge job deletes held images older than `revoked_image_retention_days` (7), checks with a HEAD request that they're gone, and sets `images_purged_at`. Support restores go through an audited admin action only (not built in C1; an admin can't bring back a switched-off share). Holds and purges back off per share, so a storage outage or one stuck share can't block the rest (SEC6C-M1, L2). When the images are purged, and at once on account deletion, the stored card text (`rendered_state`) is reduced to the item kinds with generic labels; only ids, timestamps and the reason stay (SEC6C-L3). Every S7 URL includes `card_version`, so a cached URL from before a re-render or a revoke returns the neutral image. | PO detail on Q107: an immediate neutral page, a short grace period that stays private, and deletion we can check. |
| D136 | **The public page explains its terms to outsiders** (PO 2026-11-29). Someone landing on `/s/{code}`, a recruiter for example, sees a short "What this means" section, with one line for each term the card uses, and **only** for terms on that card:<br>• **Verified good deeds:** "Each one was confirmed in person by someone else, the person who was helped or a witness, who scanned this member's live Good Deeds QR code at the time and place. Members can't verify their own deeds."<br>• **Tier (Seed, Sprout, Tree, Forest):** "An overall level that grows with verified good deeds over time. It's not a rating of the person."<br>• **Kindness Hero:** "Awarded to the top member for verified good deeds in an area for a completed month (at least 3 deeds confirmed by at least 2 different people)." The place word follows the levels of the titles on the card ("an area", "a city", or "an area or city"), with each level's configured minimums (SEC6C note a).<br>• **Badges:** "Milestones for verified good deeds, such as the first one or the tenth."<br>• **Who verifies:** a fixed line that always shows, "Verification is done by other people in the community, not by Good Deeds staff, an employer or an official body. Good Deeds checks each confirmation's time and place, and reviews unusual activity. It does not check identity documents or backgrounds."<br>The tier names come from config, and the Kindness Hero rule text uses the configured minimums (3 deeds, 2 reporters), so the wording never drifts from the rules. The same explanations appear on the in-app share preview, so the member sees what outsiders will read. | A card with no context invites over-reading, especially by recruiters. Plain definitions, and saying who verifies, keep the PRD rule "scores are never a hiring score", and the §3.5 wording rules, honest. |
| D134 | **Config namespace `showcase`** (runtime_config, versioned, as for other modules): `enabled` (kill switch), `max_active_shares`, `rate_create_per_user_day`, `rate_page_ip`, `share_page_robots` (`noindex` by default), `allow_avatar` (Q101, default true; the per-share choice is still off by default), `revoked_image_retention_days` (7, Q107). Added in the build: `max_items`, `rate_preview_user`, `rate_read_user`, `shareable_title_keys` (`["hero"]`; first places only, SEC6C-L7), `card_cache_seconds` (300, at most 300, SEC6C-L8), `render_max_attempts` (5, SEC6C-L1). Ranks are never shareable (Q102). | Same pattern as the other modules; admins can switch the feature off at once. |

---

## 3. User experience

### 3.1 Where it starts
- **Profile → "Share your achievements"**, a new button under the badges. Also a small "Share" link on each badge, title card and the deed counts, which opens the same composer with that item pre-selected.
- **The deed share sheet** gets a LinkedIn button (D131).
- Nothing on public profiles or for signed-out visitors. Only the member can share their own achievements.
- Members who haven't finished setup get the existing "Finish setting up" prompt (same rule as M6A photos).

### 3.2 The composer (one screen, mobile-first)
1. **Choose what to show.** All items start unticked:
   - verified deeds count ("23 verified good deeds");
   - tier (for example "Kindness Champion");
   - badges, choosing any of the awarded ones (with D74 medal art);
   - titles from finalised months (for example "Kindness Hero, Koramangala, Oct 2026"). **Titles include their place:** the label names the title's area or city even when "Your area" is unticked, because the place is part of the title (SEC6C note b). Only first places (Kindness Hero) are offered.
   - Ranks are never offered (Q102).
2. **Choose what about you to show:**
   - display name (on by default; the card needs a name);
   - profile photo (off by default, opt-in per share; Q101);
   - city (off by default);
   - area (off by default);
   - a link to your Good Deeds profile (on by default).
3. **Live preview** of the card exactly as LinkedIn will show it (the 1200 × 627 image, title and description).
4. **Suggested post text** (editable), in three tones to pick from: humble, grateful and inviting others (Q105).
5. **Consent step**, shown on one "Create share" button:
   - "This creates a public page anyone with the link can see. LinkedIn will keep its own copy of the preview and of your post. You can switch the page off at any time in *Profile → Shared pages*, but we can't remove copies LinkedIn has already made."
6. **After creating:** "Copy text & open LinkedIn" (copies the text, then opens the share link), "Download image", and "Copy link". On phones, "More options" uses the device share menu with the text and link (the LinkedIn app may then receive the text too; to be tested).

### 3.3 Managing shares
- **Profile → Shared pages** lists each share with:
  - when it was created;
  - what it shows;
  - its status (Live, Switched off, or "Changed: some items are no longer shown");
  - a view count, shown to the owner only (Q106).
- Actions are **Switch off** and **Open**. We don't support editing; the member makes a new share instead, so a link never changes meaning after it's posted.

### 3.4 The public share page (`/s/{code}`)
- It shows the card, the chosen items, a **"What this means"** section with one plain line per term on the card and who did the verifying (D136), and a "See on Good Deeds" link.
- When a share is switched off or unavailable, the page shows a neutral "This page is no longer available" with the Good Deeds logo and **no reason** (no blame, as in Q93).

### 3.5 Wording rules
- "Verified" always means "confirmed on Good Deeds by QR scan", explained on the page. We never say "certified" or "background-checked", and never present Good Deeds as an identity check.
- No points and no ranks (Q102).

---

## 4. Data model (proposed)

| Table | Columns | Notes |
|---|---|---|
| `showcase_shares` | `id`, `user_id`, `code` (unique), `created_at`, `revoked_at`, `revoked_reason` (`member`, `award_withdrawn`, `account_inactive`, `nothing_valid`, `admin`, `render_failed`), `images_purged_at`, `show_name`, `show_avatar`, `show_city`, `show_area`, `show_profile_link`, `card_version`, `view_count`, `last_viewed_at`; as built also `consent_at`, `revoked_by`, `images_held_at`, `rendered_state`, `render_requested_at` and the backoff columns `render_/hold_/purge_attempts` and `_retry_at` | One row per share. Nothing of the post text is stored, not even a hash (SEC6C-L9): S3 still accepts `post_text` for compatibility and ignores it. |
| `showcase_share_items` | `share_id`, `kind` (`deed_count`, `tier`, `badge`, `title`), `ref_id` (badge or title id), `value_at_share` (count, tier slug, place), `position` | The frozen selection (D127). |
| `config_versions` rows | namespace `showcase` (D134) | Migration seeds v1. |
| `feed_share_target` enum | + `linkedin` | D131. |

The images live under `showcase/live/…`, move to `showcase/held/…` the moment a share is switched off, and are purged after 7 days (D135, Q107).

---

## 5. API contract (proposed)

| # | Endpoint | Who | Notes |
|---|---|---|---|
| S1 | `GET /api/showcase/options` | onboarded member | What the member can share right now: verified count, tier, non-revoked badges, finalised titles, and whether they have an avatar. |
| S2 | `POST /api/showcase/preview` | onboarded member | Body: chosen items and personal-info flags. Returns a preview image (small, not stored) plus the title and description. Rate-limited. |
| S3 | `POST /api/showcase/shares` | onboarded member | Body as S2 plus `consent: true` (required). Creates the share and queues the card render. Returns `{code, url, status: "rendering"}`. Enforces `max_active_shares` and the daily rate. |
| S4 | `GET /api/showcase/shares` | member | Lists the member's own shares and their status. |
| S5 | `POST /api/showcase/shares/{id}/revoke` | owner, or admin | Switches a share off. The images move to held storage and the neutral page and image are served at once (D135). |
| S6 | `GET /s/{code}` | anyone | Server-rendered HTML with OG tags (D128). It always answers 200 with a neutral "no longer available" page for unknown or revoked codes (no oracle). IP rate limit. `X-Robots-Tag` follows config. |
| S7 | `GET /s/{code}/card.png` | anyone | The current card image, or the neutral image. Short `Cache-Control` (for example 1 hour). |
| S8 | `POST /api/feed/deeds/{id}/shares` | existing | Now accepts `target: "linkedin"`. |

Admin: `GET /api/admin/showcase/shares?user=` and revoke (S5), audited, for abuse reports and account actions.

---

## 6. Events and rules

- **Listens to:**
  - `AwardWithdrawn` and the badge/title revoke events from scoring;
  - account deletion from identity (`UserAnonymised`: shares switched off and their card text scrubbed at once). Identity has no event for suspensions; a suspended or blocked account makes pages neutral at view time without switching them off (SEC6C-L4), and they come back when the account is active;
  - deed withdrawals, rejections and counts-for-points changes (the doer's count);
  - `AvatarChanged` (re-render if the avatar is shown; a removed avatar falls back to initials).

  On any of these, the affected shares are re-checked (D127) and re-rendered or switched off. A sweep every 10 minutes re-checks all live shares for changes with no event (renamed members, config changes).
- **Emits:** `ShowcaseShareCreated` and `ShowcaseShareRevoked`, for audit and analytics only.
- **No notifications** for share views, and none when a share changes because of a revoke. The member already got the M6A notification for the revoke itself, and repeating it adds nothing.
- **Never touches** points, ranks, badges, titles or fraud data. Sharing gives no points, badges or boosts (Q108).
- **Job:** `showcase.purge_revoked_images` runs daily (D135).

---

## 7. Security and privacy

| Risk | Mitigation |
|---|---|
| A shared card overstates achievements after a fraud reversal | D127 live re-check on every view. A revoke switches the share and its image to neutral at once. The consent text says LinkedIn's copy can't be pulled back. |
| Someone exposes personal data by accident | Everything is opt-in, with a preview, and personal fields are off by default except the name. The page never shows deeds, places, times, other people, beneficiaries or photos of deeds. |
| A profile photo on a public page (against M6A Q86) | Off by default, and allowed only if the PO approves Q101. Served only as part of the rendered card image, never as a signed avatar URL. |
| Share links being enumerated or scraped | Unguessable codes (D130), the same neutral page for unknown and revoked codes, IP rate limits, `noindex` by default. |
| Fake "verified" claims and impersonation | Wording rules (§3.5). The card links back to a live page we control; a screenshot alone proves nothing, and the page says so. |
| Abuse of a third party's name (pasting someone else's link) | A share exists only for the signed-in member's own achievements; there's no "share someone else". |
| LinkedIn terms | No automated posting. Editable pre-filled text with a notice (D132). No LinkedIn content stored in C1/C2. LinkedIn logos only inside the app, following LinkedIn's brand guidelines. |
| DPDP | Consent is recorded per share (`created_at` + consent flag); revocation is one tap; deleting an account switches off all shares and deletes their images. |
| A public page crashes or leaks through the share renderer | Plain HTML template, everything escaped, a strict CSP, no scripts on the `/s/` page. |

A security review (SEC6C) ran before the PO review: `docs/M6C-SEC.md`, with its Response.

**Before launch (production hosting, M6B), SEC6C-M2:** the per-IP limits on `/s/*` (and every other per-IP limit) need the real visitor address. The production proxy in front of the API must set `X-Forwarded-For` (appending the address it saw), and `GD_TRUSTED_PROXIES` must list that proxy's address (or range), and nothing a visitor can reach directly. The API image runs uvicorn with `--proxy-headers --forwarded-allow-ips "$GD_TRUSTED_PROXIES"`, and `app.core.ratelimit.client_ip` believes the header only from those peers. Development: the Vite proxy sends `X-Forwarded-For` (`xfwd: true`), the default list is loopback only, and `docker-compose.yml` adds the web service's fixed address. List exact proxy addresses. In production the API port must be reachable only by the proxy.

---

## 8. Implementation phases

| Phase | Contents | Needs outside setup? | Size |
|---|---|---|---|
| **C1 Achievement share cards** | `showcase` module, migration, options/preview/create/list/revoke API, worker card renderer (Pillow + Inter), server-rendered `/s/{code}` page with OG tags, Vite proxy for `/s`, composer, *Shared pages* list, LinkedIn share link + copy text + download image, live re-check, event listeners, admin revoke, tests, SEC6C. | No. Locally testable; previews testable through a tunnel with LinkedIn's Post Inspector. | Medium-large |
| **C2 LinkedIn in the deed share sheet** | D131: a LinkedIn button and the `linkedin` share target. | No | Small |
| **C3 (later, Q103) Direct post to LinkedIn** | "Connect LinkedIn" (OAuth, `w_member_social`), a compose screen with the text and the card image, an explicit "Post to LinkedIn" button, image upload through the Images API, encrypted token storage, a 60-day expiry and "Disconnect", deleting LinkedIn data on request. | **Yes:** a LinkedIn developer app, a Good Deeds company Page, a public HTTPS callback, `GD_LINKEDIN_*` secrets. Must stay under the self-serve terms (L5). Best done after production hosting (M6B). | Medium |
| **C4 (not offered, Q104) "Add to Profile"** | An "Add to LinkedIn profile" link for **Kindness Hero titles only**, as a *Licenses & certifications* entry pointing to the share page. | A Good Deeds LinkedIn Page for the logo (optional). | Small, **but see Q104** |

**PO decision:** build **C1 + C2** now (Q98). C3 is revisited after members use C1 and hosting exists (Q103). C4 is not offered (Q104). M6C goes live for members together with production hosting (Q99).

---

## 9. Fraud and integrity checklist

- Only `verified` deeds count, and the count is re-read live. Withdrawn and rejected deeds fall out at once.
- Badges and titles come from scoring and are filtered to `revoked_at IS NULL` (as the public profile already is).
- Titles come from **finalised months only** (the month after `MonthFinalized`). Live, in-progress standings are never shareable.
- Held deeds (fraud hold): the share shows counts as scoring reports them, and never mentions a hold. There is no special rule for members with an open review (Q109).
- Sharing never affects points, ranks, badges, titles or Top ordering, and view counts are never a signal anywhere.

---

## 10. Test plan (outline)

- **Unit:**
  - item selection, and the rules for what can be shared (revoked or unfinalised items are refused);
  - live re-check that lowers or drops items and never raises them;
  - code generation and the neutral page for unknown and revoked codes;
  - rate limits and `max_active_shares`;
  - config kill switch.
- **Renderer:** golden-image tests for both sizes; long names; names in Devanagari, Kannada, Tamil and other Indian scripts drawn with the Noto fallback (Q110); a missing avatar falls back to initials.
- **Revocation (D135):** after a revoke, S6 and S7 return only neutral content, including for old `card_version` URLs; held images have no public route; the purge deletes them after 7 days, checks they're gone and records `images_purged_at`; an award withdrawal follows the same path.
- **Events:** `AwardWithdrawn`, account suspended and avatar removed each update or switch off shares.
- **HTML page:** OG tags present and escaped; no scripts; CSP; robots header; the "What this means" lines appear only for terms on the card, and the who-verifies line always shows (D136).
- **Frontend:** the composer (choices, preview, consent, copy, open LinkedIn), the *Shared pages* list, revoke, the deed share sheet LinkedIn button, and the onboarding gate.
- **Phone check:** Pixel-sized run through a tunnel; LinkedIn Post Inspector on a tunnel URL to confirm the preview shows; a real post from a test LinkedIn account by the PO.

---

## 11. Questions for the PO (Q98–Q110)

Asked in batches of 3–5, A–D with pros and cons and one recommendation, and recorded in the decision log (§12).

**Batch 1: scope and timing**
- **Q98 Scope of M6C.** A: C1 + C2 now, C3 and C4 decided later (rec). B: C1 + C2 + C3 (direct posting) now. C: only C2 (LinkedIn button on deeds) now, achievement cards later. D: everything including Add to Profile.
- **Q99 Hosting dependency.** Members only benefit once Good Deeds is publicly reachable. A: build M6C now on local infrastructure, test through tunnels, and it goes live with production hosting (rec). B: do M6B (cloud and hosting) first, then M6C. C: pull just "production hosting" forward into M6C. D: build M6C now and don't plan hosting yet.
- **Q100 Rich previews.** Q40 made all previews generic. A: rich, member-chosen previews **only** for `/s/` achievement shares; deeds stay generic (rec). B: keep everything generic, including shares (LinkedIn previews would just show the logo). C: rich previews for deeds too. D: other.
- **Q101 Profile photo on share cards.** M6A Q86 said no photos on public pages. A: allowed only on share cards, off by default, member opt-in per share (rec). B: never; initials only. C: on by default. D: other.

**Batch 2: what can be shared**
- **Q102 Ranks.** A: no ranks at all; badges, titles, tier and counts only (rec, since titles already say "Kindness Hero"). B: finalised-month ranks as "Top 3 in Koramangala, Oct 2026". C: any rank including live. D: other.
- **Q103 Direct posting (C3).** A: not now; revisit after C1 is used and hosting exists (rec). B: build it in M6C. C: never. D: other.
- **Q104 "Add to Profile" (C4).** Good Deeds isn't a certification body, and LinkedIn's form is for licences and certifications. A: don't offer it (rec). B: offer it for Kindness Hero titles only, worded as a community recognition. C: offer it for badges and titles. D: other.
- **Q105 Post text tone.** A: three editable suggestions (humble, grateful, inviting others) (rec). B: one fixed suggestion. C: no suggestion, blank. D: other.

**Batch 3: details**
- **Q106 View counts** on *Shared pages*. A: show a simple count to the member only (rec). B: no counts. C: counts plus where views came from. D: other.
- **Q107 Image clean-up** after a share is switched off. A: neutral image at once, files deleted after 7 days (rec). B: delete at once. C: keep 90 days. D: other.
- **Q108 Rewards for sharing.** A: none; sharing never gives points or badges (rec). B: a one-off "Spread the word" badge. C: points. D: other.
- **Q109 Members with an open review.** A: no special rule; shares show only settled facts (rec). B: block new shares while a review is open (neutral message). C: hide existing shares during a review. D: other.
- **Q110 Languages on the card.** Inter covers English, but not Hindi, Kannada or other Indian scripts. A: English card text; names in other scripts fall back to Noto Sans for those scripts (rec, adds fonts of about 1–2 MB). B: English only, and names that can't be drawn show initials. C: full card translations later with i18n. D: other.

---

## 12. Decision log

| Q | PO answer |
|---|---|
| Q98 | A. Build **C1 + C2** now; C3 (direct posting) and C4 (Add to Profile) are decided later (2026-11-29) |
| Q99 | A. Build M6C now on local infrastructure, test previews through tunnels, and go live when production hosting arrives (2026-11-29) |
| Q100 | A. Rich, member-chosen previews **only** for `/s/` achievement share pages; deed links stay generic as in Q40 (2026-11-29) |
| Q101 | A. Profile photo on a share card is **opt-in per share**, off by default, drawn into the card image only; an exception to Q86 limited to share cards (2026-11-29) |
| Q102 | A. **No ranks** on cards: badges, titles, tier and verified-deed count only. `allow_ranks` is dropped from config and `rank` from item kinds (2026-11-29) |
| Q103 | A. Direct posting (C3) is revisited after members use C1 and production hosting exists (2026-11-29) |
| Q104 | A. "Add to Profile" (C4) is **not offered** (2026-11-29) |
| Q105 | A. Three editable suggested texts: humble, grateful and inviting others (2026-11-29) |
| Q106 | A. A simple view count, shown to the owner only; nothing is recorded about who viewed (2026-11-29) |
| Q107 | A, with PO detail (2026-11-29). The same policy applies whether the member switches a share off or an award is withdrawn:<br>**At once:**<br>• the public page becomes a neutral Good Deeds page;<br>• OG tags and the preview image become generic branding;<br>• the original card images are no longer publicly reachable, and any image URLs are made invalid;<br>• a revoked or expired link never reveals earlier achievement information.<br>**For 7 days:** the originals are kept only in restricted storage, never behind a public URL, and reachable only through an authorised support or recovery process.<br>**After 7 days:** the originals and every derivative are permanently deleted, the deletion is checked, and its completion is recorded.<br>We never promise to remove LinkedIn's cached copies. (D135) |
| Q108 | A. No reward: sharing never gives points, badges or ranking boosts (2026-11-29) |
| Q109 | A. No special rule for members with an open review; cards show only settled facts and drop anything later withdrawn (2026-11-29) |
| Q110 | A. English card text; names in Indian scripts are drawn with bundled Noto Sans fonts as a fallback to Inter (2026-11-29) |

---

## 13. Out of scope

- Writing to LinkedIn profile sections through the API (L6: restricted to approved partners).
- Sign in with LinkedIn (L8). Could be added later as a login option, but never as identity verification.
- Recruiter verification links, certificates and a "verified portfolio" (PRD future list). These are revisited after M6C has been used.
- Automated, scheduled or reminder-driven posting (L5).
- Sponsor logos and prizes (M8).

---

## 14. Sources (read 2026-11-28)

- Share on LinkedIn: https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/share-on-linkedin
- Posts API: https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api
- Images API: https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/images-api
- Authorization code flow (60-day tokens): https://learn.microsoft.com/en-us/linkedin/shared/authentication/authorization-code-flow
- Programmatic refresh tokens (approved partners only): https://learn.microsoft.com/en-us/linkedin/shared/authentication/programmatic-refresh-tokens
- Sign In with LinkedIn (OIDC): https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2
- Consumer products overview: https://learn.microsoft.com/en-us/linkedin/consumer/
- Profile Edit API (restricted): https://learn.microsoft.com/en-us/linkedin/shared/integrations/people/profile-edit-api and https://learn.microsoft.com/en-us/linkedin/shared/integrations/people/profile-edit-api/certifications
- Link preview / Open Graph requirements: https://www.linkedin.com/help/linkedin/answer/a521928
- Add to Profile for certification providers: https://www.linkedin.com/help/linkedin/answer/53128 and https://www.linkedin.com/help/linkedin/answer/a523318 (microsite https://addtoprofile.linkedin.com refused automated fetch)
- API Terms of Use: https://www.linkedin.com/legal/l/api-terms-of-use
- Third-party (unconfirmed, for share-link behaviour): https://community.typeform.com/questions/5160 and https://support.cornershopcreative.com/support/solutions/articles/43000143381-how-to-create-pre-filled-social-share-links
