# Good Deeds: Product Requirements v2 (as built)

**Status:** v2 reflects the implementation as of 2026-12-04. Launch city: Bangalore. Pre-launch
(no cash prizes paid yet). This document restates the v1 spec (`docs/PRD.md`) and updates each
section to describe what is **actually implemented**, what is **deferred**, and the product
decisions made during the build (M1–M7B). v1 remains the frozen original spec; v2 is the
living, as-built description for evaluation.

> Make kindness visible. Make goodness contagious.

Per-feature detail lives in the milestone design docs (`docs/M2-DESIGN.md` … `docs/M7B-DESIGN.md`,
`docs/SEO-DESIGN.md`) and in `CLAUDE.md` (module map). `docs/ROADMAP.md` tracks status.

---

## 0. Implementation status at a glance

| Area | Milestone | Status |
| --- | --- | --- |
| Accounts, phone OTP, consent, QR codes, forgot-password | M1 | **Built** |
| Deeds, QR/manual-code verification, same-act grouping, self-logs, edit/withdraw | M2 | **Built** (invite-link path code-complete but **switched off**, D17) |
| Photo uploads + server-side blur pipeline, signed URLs, photo reports/decisions | M3 (media) | **Built** |
| Kindness feed: posts, likes, comments, saves, shares, follows, Top, stories, public share page | M3 (feed) | **Built** |
| Rule-based points, leaderboards (Area/City), Kindness Hero titles, badges, tier | M4 | **Built**; AI impact evaluator **shadow-only, off by default** |
| Fraud detectors + admin review/appeals, prize holds, score overrides | M5 | **Built** |
| Profile pictures + in-app notifications | M6A | **Built** |
| Transactional + notification **email** (Amazon SES), verification, unsubscribe | M6B | **Built** (email-only; browser push/FCM **deferred**) |
| LinkedIn **achievement showcase** (revocable public share pages + cards) | M6C | **Built**; monthly **challenges parked** |
| **Geographic intelligence**: anonymous deed map + fair area-vs-area rankings | M6d | **Built** |
| **Referral as a Verified Deed** (invite a friend → earn a deed) | M7A | **Built** |
| **In-person Invitations** (rotating QR → join → confirm) | M7B | **Built** |
| **Public SEO & privacy-safe Bangalore impact page** (`/impact/bangalore`, sitemap, robots) | SEO | **Built** |
| Content moderation beyond photo/comment reports (post AI pre-screen, user blocking) | M7 | **Partial / planned** |
| **Cash prizes & payouts** (eligibility, winner review, KYC/TDS) | M8 | **Not built** (eligibility rules modelled in scoring; payout flow pending) |
| Ads / sponsorship, native app, video | Future | **Not built** |

Security: four pentest findings (PT-001…004) remediated; every shipped milestone has a security
review doc (e.g. `docs/M5-SEC5.md`, `docs/M7B-SEC.md`, `docs/SEO-DESIGN.md §10`).

---

## 1. Vision, mission, principle

Unchanged from v1.

- **Vision:** everyday kindness is seen, celebrated and copied, so goodness becomes contagious.
- **Mission:** make real acts of kindness visible by letting communities recognise the people who
  do them, city by city.
- **Core principle (enforced in code):** rewards come from being recognised by others. The feed
  shows only deeds someone else reported; points, leaderboard rank and prizes come only from deeds
  verified by someone else; self-logged deeds stay private on the owner's profile and never score.
- **Product type:** a social feed of good deeds only. Ads (planned) appear only as labelled slots
  between posts, never inside a deed.

## 2. Target audience (v1 launch)

Unchanged: Bangalore residents as witnesses/reporters, doers (who carry a personal QR/ID), and
viewers. Minimum age 18.

## 3. Primary user problems

Unchanged from v1 (kindness goes unseen; good deeds get lost on general social media; claims are
hard to trust; people lack concrete prompts; doers rarely learn they were noticed).

## 4. Key decisions (as built)

| Topic | As-built decision |
| --- | --- |
| Beachhead | One city: Bangalore. |
| Verification | QR scan / manual ID+code is the live path (instant, time+location plausibility). The invite-link path is implemented but **off** (D17). Two growth paths were added: **referral-as-verified-deed** (M7A) and **in-person QR invitations** (M7B). A user can never verify their own deed. |
| Rewards | Badges, tiers, Kindness Hero titles and leaderboards are live. **Cash prizes are not yet paid** (M8); eligibility and prize-rank rules are modelled and enforced in scoring/fraud, and prize holds exist. |
| Engagement | Live: social feed (likes, comments, shares, follows, saves, stories, Top), in-app + email notifications, profile pictures, LinkedIn achievement showcase, an anonymous city map. Monthly challenges are **parked**. |
| North Star | Unique verified reports per month in the launch city (counted after same-act and daily caps). |
| AI | Rule-based scoring is live. The AI impact evaluator exists as a provider-agnostic interface and runs **shadow-only, off by default**; it never decides whether a deed is genuine. |
| Privacy | Public output is aggregate or coarse only: ward-level area names (never coordinates), no phone/email/free-text in APIs or link previews; the public map is anonymous (a dot is a deed, never a person); the public impact page is aggregate-only. |

## 5. Verification (as built)

A deed becomes **verified** through:

- **QR scan or ID + code (live).** A witness scans the doer's rotating QR, or types the doer's
  unique ID plus the 6-digit code shown under it; time and location must be plausible. Verified
  instantly. Tokens/codes are accepted for a ~30 s window plus one earlier window; the static ID
  alone never verifies.
- **Invite-link accept (built, switched off — D17).** The pending-until-accepted path exists with
  its safeguards (different phone from reporter, shared-device cap, 7-day expiry, daily invite cap)
  but is disabled by config at launch.
- **Referral credit (M7A, live).** When a member invites someone (personal `/join?ref=<handle>`
  link/QR) and that invitee completes their **first independently-verified deed** (reporter ≠
  inviter), the inviter earns **one Verified Deed** — a real `referral`-method deed with a
  non-loginable "Good Deeds" **system reporter**, no location, credited once per invitee. It folds
  into the inviter's Verified Deeds count, points, impact, leaderboards and Kindness Hero (fully
  prize-eligible, D-M7A-1), but is **never shown in the feed or on the map** and has no area. It is
  reversed if the qualifying deed is invalidated.
- **In-person invitation (M7B, live).** A member shows a stranger a **rotating in-person QR**
  (`/users/me/invite-qr`, a signed single-use token on a short window). The stranger scans it with
  their phone camera, opens `/invite/{token}`, and joins through sign-up as a full member
  immediately. The referral is recorded **awaiting the inviter's confirmation**; the inviter
  confirms (or declines) from in-app notifications / `/me/invitations`, optionally adding a private
  **recognition note** (not a deed, no points, D-M7B-5). Referral credit unlocks only after
  confirmation **and** the invitee's first independently-verified deed. Safeguards: single-use
  token (one registration per window, replay-proof), confirmation gate, 7-day expiry, and a
  volume-based `invite_anomaly` admin-review detector.

**Self-logged deeds (live).** Owners log their own deeds (category, description, date/time,
optional location) privately. They never appear in the feed, never score, and can't be converted
to verified; a witness reports separately via QR/ID. Owner can edit/delete.

**Profile counts (live).** Public **Verified Deeds** count uses the same same-act rule as the
leaderboard (20 witnesses of one act count as 5; 100 separate acts count as 100). Self-logs,
unverified, rejected and withdrawn deeds are excluded. The Self-log count is private (Q55). Public
profile shows Verified Deeds, Badges, Kindness Hero titles, Followers/Following, tier; points are
owner-only.

**Monthly reporting limits (live, config).** Per IST month: ≤15 reports per reporter–doer pair and
≤150 total across all doers. Withdrawn reports still use a slot; warnings appear near the limits.

**Edit/withdraw (live).** A reporter can edit category/description/beneficiaries (append-only
history) and withdraw a verified deed within 24 h of verification (config); after that, edits never
change points. Time, location, doer and method are immutable. Withdrawing a counted report in a
same-act group promotes the oldest uncounted report from an uncounted reporter.

**Account deletion (live).** Deleting anonymises the user's deeds (`UserAnonymised`) rather than
removing them; showcase pages and other surfaces re-check and go neutral.

**Anti-collusion & fraud (M5, live).** Diminishing points for repeat reporter–doer pairs; daily cap
(10 counted deeds/doer/day); same-act cap (5 within 200 m / 2 h); reporter-concentration cap (≤30%
of a doer's prize-rank points from one reporter); rotating QR + time/location plausibility. Plug-in
detectors: **reciprocal, ring, shared_device (PT-004), concentration, content, and invite_anomaly
(M7B)**. A detector only opens an admin-review case and changes nothing automatically (D98); only
an admin confirms after asking the people to explain (D99); members never see the word "fraud",
case types or other subjects (D101); irreversible steps wait until a decision is final (D100), with
one appeal to a different admin. Conflicted admins are blinded to those cases (D90).

## 6. Features (as built)

### 6.1 Identity & profile (M1, M6A, M6B)
Email / Google / Facebook sign-up + phone OTP; consent capture; forgot-password via phone (SMS
code → new password → all sessions revoked), with a neutral reply that never reveals whether a
number has an account. **Email verification (M6B):** password sign-ups get a single-use hashed 24 h
link; social logins are verified by the provider; every password reset sends a "password changed"
email. Roles (member/moderator/admin) change only via an audited server CLI. **Profile pictures
(M6A):** uploaded through the media pipeline (square-cropped WebP), shown wherever a person is
named; reportable; an admin removal holds the image 90 days.

### 6.2 Reporting & verification (M2)
Personal QR + unique ID always one tap away; report a deed about someone else by scanning/typing;
add text, up to 4 photos, category, location and beneficiaries count. Same-act grouping (within
200 m / 2 h): first 5 verified reports count and earn the doer points; later ones are shown as
extra witnesses.

### 6.3 Kindness feed (M3)
Scrollable feed of verified deeds by others; like, comment (kind-words filter, no links/phone
numbers), save (private), share (WhatsApp / copy link / device menu) and follow (one-way, counts
public, lists private). Tabs: Nearby (Bangalore), Following (deeds where someone you follow is doer
or reporter), Top (rolling week/month/year, scored by likes + 3×comments, doer/reporter self-likes
weighted zero). **Stories** rings at the top for recently verified deeds in your network. Photos
only (video deferred); faces not auto-blurred, optional per-face blur applied once server-side with
the original deleted; doer, uploader and admins can remove photos with the privacy rules of v1 §6.
Public per-deed share page (`/api/public/deeds/{id}`) for verified, visible deeds only; generic
link previews (no deed data). Feed visibility is per-owner (doer and reporter each own their hide)
and never affects verification, counts, points or rank.

### 6.4 Notifications (M6A in-app, M6B email)
In-app notifications for recognitions, verification, likes/comments, reviews and account-safety;
text is rendered at read time (so withdrawn/hidden deeds read neutrally and never name who
withdrew), with grouping, daily caps, no self-notifications and silent mutes. **Email** mirrors
eligible in-app rows via Amazon SES (Mumbai) with per-category opt-out and one-click
List-Unsubscribe; account-safety email is always on; bounces/complaints suppress via a
signature-verified SNS webhook. Browser push / FCM is **deferred**.

### 6.5 Scoring, leaderboards, titles, badges, tier (M4)
Rule-based points ledger (append-only); Area (ward) and City leaderboards live (State/Country
configurable, shown as locked); monthly Kindness Hero titles; badges; public tier (Seed → Forest).
Details in §9. AI impact evaluator runs shadow-only, off.

### 6.6 Geographic intelligence (M6d)
A public-facing but **anonymous** city map (`/map`, MapLibre + free tiles): per-ward verified-deed
counts, an anonymous scatter layer (each dot is a deed placed with ward-bounded displacement — no
identity, no true coordinate, unreconstructable), category distribution and monthly stats, plus
**fair area-vs-area rankings** (a ledger-based, log-scaled composite, aggregate-only — not raw
counts). The anonymity invariant: a dot is a deed, never a person; nothing reaches contributor
identity.

### 6.7 Growth: referral & in-person invitations (M7A, M7B)
See §5. "Invite a friend" (shareable link) and "Recognise someone new" (in-person rotating QR);
both ultimately credit the inviter with one Verified Deed, folded into existing metrics, with
anti-farming safeguards.

### 6.8 LinkedIn achievement showcase (M6C)
Members create revocable public share pages of **settled** achievements only (verified-deed count,
tier, unrevoked badges, first-place Kindness Hero titles from finalised months — never points or
ranks). Served at `/s/{code}` as plain HTML with OG tags, strict CSP and noindex, plus a rendered
share card image. Every view re-checks live and can only lower or drop items; revocation goes
neutral at once.

### 6.9 Public discovery & Bangalore impact (SEO)
A server-rendered public page `GET /impact/bangalore` — "Together, Bangalore is making a
difference" — showing the current IST month's **verified good deeds**, **people helped** and
**active areas**, aggregate-only (no identities). Plus `GET /api/public/impact/bangalore` (JSON),
`/robots.txt` and `/sitemap.xml`. Indexing is page-level: only `/`, `/guidelines` and
`/impact/bangalore` are indexable; every private page (profiles, deeds, leaderboards, settings)
defaults to `noindex`. See §9 for how the totals are computed.

### 6.10 Moderation (M3 + planned M7)
Photo reports and comment reports with moderator/admin review and decisions are **built** (in media
and feed). Post reporting, AI pre-screening of content, and user blocking are **planned** (M7).

### 6.11 Prizes, ads, challenges (planned / parked)
Monthly cash prizes (M8) are **not built**: eligibility rules, prize-rank flags and prize holds are
modelled and enforced, but winner review, KYC/TDS and payout tracking remain. Ads/sponsorship and
monthly challenges are **not built / parked**.

### 6.12 Admin & analytics
Admin review surfaces for fraud cases, appeals, photo/comment decisions and score overrides are
built. The full analytics dashboard (North Star trends, funnels, revenue) is **partial/planned**;
the public impact aggregate (§6.9) is live.

## 7. Future features (not v1)

Local business gifts/vouchers and charity donations; local help requests; multi-city expansion and
global feed; organisation/NGO accounts; native mobile app; video posts; browser push. **Partially
delivered:** LinkedIn professional recognition now exists as the opt-in achievement showcase
(§6.8); full account-linking / recruiter verification remains future.

## 8. Data model (as built, conceptual)

Core v1 entities remain (**User**, **DoerCode**, **Deed**, **Region/Area**, **SameActGroup**,
**VerificationEvent**, **Invite**, **SelfLog**, **DeedRevision**, feed **Post/Like/Comment/Share/
Follow**, **ImpactEvaluation**, **PointsLedger**, **ScoreOverride/AuditLog**, **ScoringConfig**,
**LeaderboardConfig**, **FlagCase**, **Badge/UserBadge**, **Notification**). `Deed.status` ∈
{pending, verified, unverified, rejected, removed, withdrawn}; `verification_method` ∈
{qr_scan, invite_accept, **referral**}.

**Added since v1 (implemented):**
- **Referral** (M7A/M7B): inviter, invitee, `source` (link/qr), status
  (awaiting_confirmation → confirmed/declined/expired), `credit_deed_id`/`credited_at`,
  `recognition_kind`/`recognition_note`, expiry.
- **InviteConsumption** (M7B): single-use record per inviter+QR-window (replay-proof).
- **Users.is_system** (the "Good Deeds" referral reporter account); **Users.avatar_ref**.
- **Media**: photo variants, blur regions, photo reports and append-only `photo_decisions`.
- **Notifications**: per-person rows (ids only), preferences, mutes; **notification_deliveries**
  + **email preferences** + **email_suppressions** (M6B).
- **Showcase**: revocable share records with rendered-state and held images (M6C).
- **Scoring/fraud append-only**: `points_ledger`, `impact_evaluations`, `month_finalizations`,
  `ai_tiebreak_shadow`; `flag_cases`/`flag_case_users`/`flag_case_deeds`/`flag_case_decisions`/
  `flag_case_deed_outcomes`, `prize_holds`, `score_overrides`, `concentration_signals`,
  `explanation_reminders`.
- **Config**: versioned, append-only `config_versions` (one namespace per area: identity, deeds,
  media, feed, leaderboard/scoring, fraud, notifications, showcase, geo, referral, invite_qr).
- **Areas**: 369 Greater Bengaluru ward polygons (PostGIS); a deed's coordinates are matched to a
  ward server-side and only the ward **name** ever leaves the deeds module.

`ProfessionalLink` is partially realised by the showcase; `Prize/PrizePayout`,
`Sponsor/AdPlacement`, `Challenge/ChallengeParticipation` remain modelled-but-not-built.

## 9. Scoring methodology (as built)

**Launch (live):** rule-based points — base points by category (every category 10 at launch),
+2 photo bonus, minimum 4 for spam/empty (text rules), earned once the photo is processed and never
removed if a photo is later deleted. Reporter: 2 points per verified deed, 1 beyond the same-act
cap, capped at 10 reporting days' worth per IST day; reporter points never count toward rank.
Repeat reporter–doer pair per IST month: reports 1–3 = 100%, 4–7 = 75%, 8–15 = 50% (both roles).
Points count in the IST month of verification, provisional for the 24 h withdrawal window, then
fixed. **Referral deeds** are scored on the normal path but specially: no pair dampening, no
system-reporter award, null counterpart (kept out of concentration and the distinct-reporter
tie-break).

**AI (shadow-only, off):** a provider-agnostic `ImpactEvaluator` assigns 0–100 sub-scores
(impact 30%, severity 20%, number 15%, effort 15%, sustainability 10%, selflessness 10%) with an
evidence cap (text 40 / +media 70 / +independent report 100). It sees only category, redacted
description, people-helped count and evidence level — never photos, locations, timestamps,
identities, or feed popularity. It never decides genuineness and never changes ranks until a
reviewed go-live.

**Leaderboard (live):** rank score = counted verified deeds (after daily + same-act caps) + doer
points; only prize-rank-eligible deeds count toward prize positions. Area + City levels on;
monthly IST boards; tie-break by distinct reporters, then distinct active days, then (later) AI.
Kindness Hero titles taken from final rankings (Ward needs ≥3 counted deeds from ≥2 reporters;
City titles await City go-live; a "Featured City Top Performers" section is shown). Months finalise
after month end + 24 h + margin. Badges: first recognition, 5/25/100 deeds, 10/50 witnessed.
Tiers Seed/Sprout/Tree/Forest public; points private.

**Public impact aggregate (SEO):** `deeds.service.monthly_impact` counts deeds with
`status='verified' AND counts_for_points` in the current IST month, **excluding referral credits**;
`people_helped = SUM(COALESCE(beneficiaries_count, 1))` (beneficiaries reached, not deduplicated
unique people); `active_areas = COUNT(DISTINCT ward)`. Aggregate-only.

## 10. Evaluation / lifecycle workflow (as built)

1. **Submit** → basic checks (time/location plausibility, reporter ≠ doer, monthly limits) →
   same-act grouping → saved (feed only once verified).
2. **Verify** → QR/manual-code instantly (invite-accept path off). Growth paths: referral credit on
   the invitee's first independent deed (M7A); in-person QR join awaiting inviter confirmation
   (M7B).
3. **DeedVerified** event (transactional outbox) → feed projection synced → rule-based points
   written → AI evaluation run in shadow → notifications → geo/impact aggregates reflect it.
4. **Fraud detectors** run on verification events → suspicious patterns open an admin-review
   FlagCase (changes nothing automatically).
5. **Review** → admin asks the people to explain → decision → one appeal to a different admin →
   irreversible steps (rejection, title/badge revocation, prize hold) applied only when final.
6. **Corrections** → reversal rows in the append-only ledger + audit entries.
7. **Monthly** → boards finalise; (M8, pending) prize-eligible winners reviewed by a human before
   any payout.

## 11. Architecture (as built)

**Shape:** a **modular monolith** (FastAPI). Each module imports only `app.core` and other modules'
`service.py`; cross-module side effects go through **domain events** via a transactional outbox
(`emit` → `outbox_events` → periodic dispatch → idempotent handlers). A test
(`tests/test_architecture.py`) enforces the boundaries. All tunable product rules live in
**versioned, append-only runtime config** (`config_versions`), never hard-coded. The app is
stateless; AI evaluation, fraud checks, notifications, email and media processing run as background
jobs (Procrastinate on Postgres).

**Modules (as built):** `identity`, `deeds` (incl. referral M7A/M7B), `media`, `feed`, `scoring`,
`fraud`, `notifications` (incl. email), `showcase`, `geo`, `seo`. (`rewards`/prizes, `challenges`,
`ads`, full `moderation`/`analytics` from the v1 module map are **not yet built**.)

**Clients:** a mobile-responsive React web app (QR scanning via the browser camera); a web admin
surface for review. Native apps are future.

## 12. Resolved decisions & open items

**Resolved (added since v1):** M4 scoring (Q45–Q57); M5 fraud/review principles (D90, D95,
D98–D102); M6A notifications (Q89–Q97); M6B email-only, SES, verification gate (D144–D151); M6C
showcase (Q102, Q107, D127, D128, D136); M6d anonymous geo (Q1–Q10, anonymity invariant); M7A
referral (D-M7A-1…4, fully prize-eligible with anti-farming); M7B in-person invitations
(D-M7B-1…5: single-use QR, frictionless join, signed token, hard-guards + detector, credit vs.
recognition separate); SEO (hybrid rendering, aggregate-only impact, page-level noindex default).

**Open / deferred:**
- **M8 cash prizes & payouts** — eligibility is modelled; winner review, KYC/PAN/TDS and payout
  tracking are not built. Confirm tax/compliance with a CA before the first payout.
- **AI impact go-live** — stays shadow-only until the shadow comparison is reviewed and legal
  clears it.
- **Monthly challenges** — parked (design kept).
- **Invite-link accept path** — built but off (D17).
- **Browser push / FCM**, **video posts**, **ads/sponsorship**, **native app** — not built.
- **Production object storage (GCS)** and **real SES infra** — code-complete; await deployment
  configuration (dev uses SeaweedFS and a console email provider).

## 13. Revenue model (v1)

Unchanged in intent; **not yet built**. Planned: labelled ads between feed posts (≤1 in 8),
sponsored monthly challenges and prizes, later organisation editions. Prize pool: fixed launch
budget for the first months, then ~30–40% of prior-month revenue plus sponsor funds, so payouts
never exceed income.

## 14. Tech stack (as built)

- **Frontend:** React 19 + TypeScript (Vite), Tailwind CSS v4, React Router, TanStack Query;
  MapLibre (`react-map-gl` + `maplibre-gl`) for the geo map with free OpenFreeMap tiles;
  mobile-responsive; QR scanning via the browser camera.
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0 + Alembic, Pydantic v2. Modular monolith with a
  transactional outbox and versioned runtime config.
- **Database:** PostgreSQL 16 + PostGIS (ward polygons, spatial matching).
- **Background jobs:** Procrastinate (Postgres-based queue).
- **Object storage:** S3-compatible — SeaweedFS in local docker-compose; Google Cloud Storage
  (asia-south1) the production target, via signed URLs only.
- **Email:** `EmailProvider` protocol — console in development, Amazon SES (Mumbai) SMTP in
  production; SNS webhook for bounces/complaints.
- **AI:** provider-agnostic `ImpactEvaluator`; shadow mode, off by default.

## 15. Compliance notes (confirm with legal / CA before launch)

- **Minimum age 18** for v1 accounts.
- **DPDP Act 2023:** consent at sign-up for phone, location, device fingerprint and photos; privacy
  notice; access/deletion (deletion anonymises deeds). Public surfaces expose only coarse ward
  names and aggregates; the anonymous map and public impact page carry no identities.
- **Photos:** no auto-blur; optional per-face blur (original deleted); admin-reviewed removals;
  confirm guardian-consent requirements for any under-18 imagery before launch.
- **Prizes (M8):** TDS (Section 194B); collect PAN and payout KYC on `PrizePayout` before paying;
  hold prize claims and payout-detail changes for a window after a password reset (SIM-swap
  protection) — to implement with M8.
- **SEO/search:** only the welcome, guidelines and aggregate impact pages are indexable; all
  user/deed/leaderboard pages default to `noindex, follow`.
