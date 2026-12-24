# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Good Deeds is a social feed of good deeds that people **witness others** doing, launching in Bangalore. `docs/PRD.md` is the source of truth for product rules (verification, caps, scoring, prizes). Check it before changing business logic. Every tunable limit there (same-act cap, daily caps, invite expiry, 30% reporter concentration, evidence caps) must be stored in config rows, never hard-coded.

The build is split into milestones M0–M8 (`docs/ROADMAP.md`). Each milestone is reviewed by the user before the next one starts.

## Commands

Full stack (Postgres+PostGIS, SeaweedFS object storage :8333 + bucket setup, migrations, API :8000, worker, web :5173):
```
docker compose up -d --build
```
Run it again (with `--build`) after any dependency change (`backend/pyproject.toml`/`uv.lock`, `frontend/package.json`/lockfile): the images install dependencies at build time, and only `backend/app` and `frontend/src` are bind-mounted.

Backend (`cd backend`, Python 3.12, managed with `uv`; tests need the `db` container running):
```
uv sync
uv run pytest                                   # all tests (uses DB gooddeeds_test, auto-created + migrated)
uv run pytest tests/test_events.py::test_run_handler_is_idempotent   # single test
uv run ruff check . && uv run ruff format .
uv run mypy app tests                           # strict
uv run alembic revision --autogenerate -m "..." # then review the file
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
uv run procrastinate --app=app.core.jobs.job_app worker
uv run python -m app.modules.identity.cli set-role <handle> member|moderator|admin --reason "..." --operator "<your name>"
                                                # the only way to change a role (no HTTP endpoint); audited, bumps token_version
                                                # in Docker: docker compose exec api python -m app.modules.identity.cli set-role ...
GD_TEST_STORAGE_URL=http://127.0.0.1:8333 uv run pytest tests/test_storage_integration.py tests/media
                                                # real-storage tests (need `docker compose up -d storage storage-init`); skipped when unset
```

Frontend (`cd frontend`, React 19 + TypeScript + Vite + Tailwind v4; `/api` is proxied to the backend):
```
npm run dev
npm test                                        # vitest
npx vitest run src/features/home/HomePage.test.tsx -t "healthy"   # single test
npm run lint && npm run typecheck && npm run format:check
```

## Architecture

**Backend: modular monolith** (`backend/app`).
- `core/`: shared infrastructure:
  - `config` (env vars prefixed `GD_`): deployment settings only (secrets, URLs, token lifetimes, cookie flag, providers)
  - `runtime_config` (versioned, append-only `config_versions` rows; one namespace per area, typed by a `RuntimeConfig` subclass with no defaults, read with `load()`, changed with `publish()`). All product limits live here, including M1's OTP and rate limits
  - `db` (async SQLAlchemy over psycopg 3)
  - `events` (transactional outbox)
  - `jobs` (Procrastinate queue in Postgres)
  - `audit` (append-only log)
  - `security` (argon2 hashing off the event loop, JWT, keyed hashes with a purpose prefix)
  - `ratelimit` (fixed-window counters in Postgres; the `Limiter` dependency)
  - `errors` (`AppError` subclasses → JSON `{detail, code}`; services raise these, routers stay thin)
  - `sms` (provider interface; `console` is dev-only)
  - `email` (M6B): transactional and notification email behind an `EmailProvider` protocol — `console` in development, `smtp` (Amazon SES, Mumbai) in production, using the stdlib SMTP off the event loop (no new dependency). `OutgoingEmail` rejects CR/LF/NUL in headers. Settings are `GD_EMAIL_*`/`GD_SMTP_*`, refused outside development like SMS. No browser push/FCM (deferred)
  - `storage` (M3): object storage through the S3-compatible API only (`ObjectStorage` protocol; `S3Storage` on boto3 with SigV4 presigned PUT/GET; `MemoryStorage` for tests). Only this file talks to the store; get it with the `get_storage` dependency. Settings are `GD_STORAGE_*`; development keys are refused outside development
- `modules/<name>/`: feature modules. Each must be listed in `modules/registry.py`. Its `router.py`, `models.py`, `handlers.py` and `jobs.py` are imported automatically. Private helpers are `_name.py`.
- **Module boundary rule:** a module may import only `app.core` and another module's `service.py`. Cross-module side effects go through domain events, never direct calls. `tests/test_architecture.py` enforces this.
- **identity** (M1): accounts, sessions, phone OTP, consent, QR codes, forgot password (M2 addition: `/api/auth/password/forgot` and `/reset`; `phone_otps.purpose` keeps phone-verify and reset codes apart; a reset revokes all sessions and bumps `token_version`). M6B addition: **email verification** — a single-use, hashed, 24 h token (`email_verifications`, `_email_verify` service helpers), `EmailVerificationRequested` on password sign-up, and `POST /auth/email/verify` + `POST /users/me/email/verify/resend`. OAuth/Google sign-ins are verified at creation; `users.email_verified_at` (from 0002) is the flag, surfaced as `Me.email_verified`. Verification gates only non-transactional email, never a product action (D144).
  - Other modules use its `service.py`: `CurrentUser`, `OnboardedUser` (adult + consents + verified phone), `require_role`, `resolve_qr_token` and `resolve_manual_code` (both return a `ResolvedDoer` with the token window; the static short ID alone never resolves), `phone_hashes`, `device_hash`, `device_hashes`, `public_summaries`, `is_active`; M3 adds `ReviewerUser` (moderator or admin), `onboarding_status`, `get_user_by_handle`. QR window and grace come from the `qr` config namespace (`_qr.QrConfig`); OTP and auth rate limits from the `identity` namespace (`_limits.IdentityLimits`).
  - **Roles** (`member`, `moderator`, `admin`) change only through `identity/cli.py` (`set-role <handle> <role> --reason ... --operator ...`, see Commands). It writes `audit_log` (`role.changed`) and bumps `token_version`. There is no HTTP endpoint for it.
  - **Auth model:** short-lived JWT access token held in browser memory. A rotating refresh token in an httpOnly cookie on `/api/auth`, stored hashed. `users.token_version` in the JWT lets `revoke_all_sessions` kill access tokens too.
- **deeds** (M2): QR scans, deeds (QR and invite paths), same-act grouping, invites, edit/withdraw, self-logs, profile deed counts. One module because verification, grouping and acceptance change a deed in one transaction. Design and decisions: `docs/M2-DESIGN.md`.
  - **Referral as a Verified Deed (M7A, `docs/M7A-DESIGN.md`, security review `docs/M7A-SEC.md`):** a third `verification_method`, `referral`. `identity` captures the inviter at sign-up (`ref` = the inviter's handle, from `/join?ref=`) and emits `MemberReferred`; `deeds/_referral.py` records the `referrals` row and, on the invitee's first independently-verified counted deed (reporter ≠ inviter), creates the inviter's **referral credit deed** (doer = inviter, reporter = the non-loginable "Good Deeds" system account `users.is_system`, no location, its own singleton group, counted). It is credited once per invitee (`referrals.invitee_user_id` unique), kept out of the feed/map (`feed.sync_post` skips `referral` deeds; it has no area), and reversed if the qualifying deed is invalidated (back to pending for re-credit). It is fully prize-eligible (D-M7A-1): `scoring` awards it on the normal `DeedVerified` path but treats `referral` deeds specially — no pair dampening, no system-reporter award, and a null `counterpart_user_id` (out of concentration and the distinct-reporter tie-break). Limits: the `referral` config namespace (`_limits.ReferralConfig`: `enabled`, `require_independent_reporter`, `block_credit_on_shared_device`, `credit_category`, `prize_rank_monthly_cap`). The system account is excluded from handle lookups, the feed, and leaderboards.
  - **In-person Invitations (M7B, `docs/M7B-DESIGN.md`, security review `docs/M7B-SEC.md`):** builds on M7A. A member shows a rotating in-person invite QR (`identity/_qr.py` purpose `invite-qr`, `GET /users/me/invite-qr`); a stranger scans it, opens `/invite/{token}`, and joins through sign-up carrying the signed single-use `invite_token`. `identity` consumes the token-window once (`invite_consumptions`, replay-proof) and emits `MemberReferred(source="qr")`; the referral is recorded `awaiting_confirmation` (the QR path, unlike the auto-confirmed link path). Referral state machine (`awaiting_confirmation → confirmed | declined | expired`): the inviter confirms or declines from `GET /me/invitations` (`POST /referrals/{id}/confirm|decline`, owner-only 404, idempotent), with an optional private **recognition note** (not a deed, no points, D-M7B-5); `deeds.expire_referrals` (every 15 min) expires stale ones. Referral **credit** (the M7A Verified Deed) is now gated on `confirmed` **and** the invitee's first independently-verified deed, tracked by `credit_deed_id`/`credited_at`. An `invite_confirm` notification deep-links the inviter to `/me/invitations`. Abuse defences: single-use tokens, the confirmation gate, and a volume-based `invite_anomaly` fraud detector (admin-review only; a subject-only case). Migrations 0042–0045; new `invite_qr` config namespace.
  - Limits come from the `deeds` config namespace (`_limits.DeedLimits`).
  - Lock order (keep it, to avoid deadlocks). QR deed: `reporter_month` advisory lock → scan row → `same_act` advisory lock → deed rows. Invite create: `reporter_month` → `invites` advisory lock. Accept: `reporter_month` advisory lock (reporter read unlocked first by token, then re-checked on the locked invite row) → invite row → `shared_device` advisory lock → pending deed row → `same_act` (safe because a pending deed is in no group yet). Withdraw: invite row → `same_act` → deed row.
  - Invites are switched off by config (`invites_enabled`, PO decision D17); invite tests turn them on with the `invites_on` fixture.
  - Responses and event payloads never contain coordinates, phone numbers or free text, and never name the doer of a pending deed. Non-owners get 404, not 403.
  - Other modules use `deeds/service.py` (`get_deed`, `get_deeds`, `deeds_for_doer`, `same_act_group_view`, `area_name`, `category_labels`, `self_log_owner`). The deed events are re-exported there for subscribers.
  - Area names (M3): `_areas.py` sets `deeds.area_id` from the `areas` table (ward polygons) when a deed is created or accepted; only `area_name` ever leaves the module, never coordinates. The seed file `data/bangalore_areas.geojson` holds the 369 GBA wards (source in `data/ward_candidate/AREAS_SOURCE.md`, display names from `data/ward_candidate/names.csv`); migration 0017 re-seeds `areas` from it and recomputes `deeds.area_id`.
- **media** (M3): photo uploads (presigned PUT to `staging/`, then `complete`, then attach to a deed or self-log with blur regions), the processing worker (server-side blur, WebP variants under `photos/`, raw upload deleted), signed GET URLs, uploader/doer removal, photo reports and the moderator/admin decisions (keep / remove / restore; admin removal moves the variants to `held/`). Limits: `media` namespace (`_limits.MediaLimits`). Design and decisions: `docs/M3-DESIGN.md`.
  - Other modules use `media/service.py` (`public_photos`, `sign_variants`, ...). `media/service.py` and its private files never import `feed`; only `media/router.py` may read `feed.service` (D30, checked by `tests/test_architecture.py`).
  - Jobs (queue `media`): `process_queued` (every 5 s), `move_objects` (1 min), `purge_deleted` and `sweep_late_puts` (5 min), `expire_uploads` (30 min), `purge_detached` (hourly), `purge_removed` and `sweep_staging` (nightly).
  - Profile pictures (M6A, `docs/M6-DESIGN.md`): photo purpose `avatar` through the same upload/worker pipeline, with a server-side square crop to 96/256/512 px WebP (`_avatars.py`). `AvatarChanged` → identity stores `users.avatar_ref`, and every person ref carries an opaque `avatar` (null for unavailable accounts, on public/signed-out endpoints, and on fraud case/appeal screens, PO Q97). Browsers swap refs for signed URLs in one batched `POST /media/avatars/urls` (signed-in only; nulls while `avatars_enabled` is off). Reports use the photo queue (child reports first, `impersonation` reason); an admin removal holds the picture 90 days and blocks new uploads for 24 h (Q95).
- **notifications** (M6A, designed in `docs/M6-DESIGN.md`, security review `docs/M6-SEC6.md`): in-app notifications only (email and push are M6B). Handlers on deeds, feed, media, scoring and identity events write one row per person holding ids only; text is rendered at read time, so withdrawn or hidden deeds read "This deed is no longer available" and never name who withdrew (Q93). Grouping, daily caps, no self-notifications, silent mutes and preferences ("Account & safety" and "Reviews" can't be switched off). Network rows (people you follow, Q89) and "also commented" rows are capped fan-outs. From fraud it hears only the member-safe `MemberReviewUpdate` and `ReviewsSeen` (never fraud wording, case data or other people, D101); from scoring only event classes (incl. `AwardWithdrawn`). Nobody imports notifications. Limits: `notifications` namespace. Jobs: network fan-out and purge (90 days); the review reminder is fraud's own daily `fraud.remind_explanations`.
  - **Email delivery (M6B, `docs/M6B-DESIGN.md`, security review `docs/M6B-SEC.md`):** a delivery row is created beside an email-eligible in-app row in the same transaction (`_email.enqueue_for_notification`, one per group, D151); the `notifications.send_email` job claims due `notification_deliveries` rows `FOR UPDATE SKIP LOCKED` and applies eligibility at send time — per-category opt-out, verification gate, `email_suppressions`, per-recipient daily cap — then sends via `core/email` with backoff retries. Email categories (`account_safety` locked, `recognition`, `reviews`, `moderation`, D149) are their own set with `notification_email_preferences` + a signed one-click `List-Unsubscribe` (RFC 8058). SES bounce/complaint comes in through a signature-verified, topic-allowlisted SNS webhook (`_sns.py` → `email_suppressions`). Bodies are static templates rendered from ids; the delivery log stores no address/subject/body (D150). Which kinds email, caps, backoff and categories live in the `notifications` config `email` block.
- **showcase** (M6C, designed in `docs/M6C-DESIGN.md`, security review `docs/M6C-SEC.md`): member-created, revocable LinkedIn achievement shares. The member picks settled items only: verified deed count, tier, unrevoked badges, and first-place Kindness Hero titles from finalised months. Never points or ranks (Q102). `/s/{code}` and `/s/{code}/card.png` are served by the API at the root (a module `root_router`, proxied by Vite `^/s/`) as plain HTML with OG tags, no scripts, strict CSP and noindex. The page explains its terms to outsiders (D136). Every view re-checks live and can only lower or drop items (D127). Public views never change state; a suspended owner shows neutral without revoking. Cards are rendered by the worker with Pillow (bundled Inter + Noto Indic fonts, FriBiDi/Raqm in the image). Revocation (Q107): neutral at once, images moved to `showcase/held/`, purged after 7 days with a HEAD check, and `rendered_state` scrubbed. Hears `AwardWithdrawn`, `AvatarChanged`, `UserAnonymised` and deed changes; never imports fraud, and nobody imports showcase. Limits: `showcase` namespace. Jobs: render, hold, purge and re-check sweep. Client IPs for every per-IP limit come from `X-Forwarded-For` only via `GD_TRUSTED_PROXIES`.
- **feed** (M3): the feed projection `feed_posts` (kept by handlers for `DeedVerified`, `DeedWithdrawn`, `DeedRejected` through one idempotent `sync_post`; every read re-checks the deed live), visibility (each of doer and reporter owns their hide), likes, comments (kind-words filter, no links or phone numbers), saves, shares, follows, Top snapshots, the public share page (`GET /api/public/deeds/{id}`, no login), comment reports and their review. Limits: `feed` namespace (`_limits.FeedLimits`); comment-report limits are read from the `media` namespace (`_shared_limits.py`, read only).
  - Visibility is separate from deed status, counts and prizes: no scoring, points, rewards or leaderboard code may import `app.modules.feed` (`tests/test_architecture.py`).
  - Reading needs `CurrentUser`; likes, comments, saves, follows and comment reports need `OnboardedUser`. Photo reports are open to anyone (per-IP limit). Review endpoints under `/api/admin/*` need `ReviewerUser`, and nobody decides a case on a deed they reported, did, or uploaded photos to.
  - Stories (D73, `_stories.py`): rings at the top of the home feed for listed deeds verified in the last `story_window_hours`, in the reporter's ring (blue, reported) and the doer's (green, verified), for the caller's network (self, following, followers). No copies of deeds; seen state in `story_views` (migration 0024).
  - Jobs: `feed.refresh_top` (every minute; each Top period refreshes when due), plus `feed.erase_deleted_comments` and `feed.prune_story_views` (nightly).
- **scoring** (M4, designed in `docs/M4-DESIGN.md`): rule-based points ledger, leaderboards per region level (ward = "Area", city, state, country; each level is switched on by `enabled` in the `leaderboard` config: Area and City are on (D71, D76), State and Country off; the UI shows disabled levels as locked tabs and "Coming soon"; `GET /scoring/users/{handle}/ranks` gives a person's rank per level from the same snapshots, shown on profiles to signed-in viewers; plus "Featured City Top Performers" by registered city from `leaderboard.featured_cities`, D72), Kindness Hero titles, badges, tier; AI shadow evaluator in slice M4b, off by default. It may import only `app.core`, `deeds.service` and `identity.service` (never `feed` or `media`).
- **fraud** (M5, designed in `docs/M5-DESIGN.md`, security review `docs/M5-SEC5.md`): a baseline fraud and review system built to be replaced in parts (D102). Detectors are plug-ins in `fraud/detectors/` (one `Detector` protocol, one registry list; reciprocal, ring and `shared_device` today, plus concentration and content cases raised from scoring events, and `invite_anomaly` (M7B) opened on an abnormal burst of in-person QR invites per inviter — a subject-only case, admin-review only). `shared_device` (PT-004) flags a doer whose counted QR verifications in a window come from ≥ `shared_device.min_distinct_reporters` reporters sharing one `device_hash`/`ip_hash`; the hashes are compared inside `deeds.service` (`doer_witness_device_clusters`) and never leave it (D95). PO principles: a detector only opens a case for admin review and changes nothing else (D98); only an admin confirms, after asking the people involved to explain (D99); people get a decision notice and one appeal to a different admin, and irreversible steps (deed rejection, title/badge revocation) wait until the decision is final (D100); members never see "fraud", case types or other subjects (D101). A confirmed exclusion is a prize hold that `scoring.reconcile_deed` applies; rejection goes through `deeds.service.reject_for_fraud` once final (`fraud.finalize_decisions`, hourly). Conflicted admins get 404 on cases, appeals and override requests and don't see those audit rows (D90, Q82). Score overrides live in `scoring`: changes of more than `override_second_admin.max_cut_points` from the rule points, or to 0, need a second admin (Q77, Q79, Q80). It may import only `app.core`, `deeds.service`, `identity.service` and named scoring event classes; allow-lists in `tests/test_architecture.py`. Limits: `fraud` namespace (`_limits.FraudConfig`).
- **seo** (public discovery, `docs/SEO-DESIGN.md`): makes Good Deeds indexable by Google/Bing while keeping individuals out of the index — aggregate totals only. A `root_router` server-renders the public **Bangalore monthly impact** page `GET /impact/bangalore` (plus a JSON `GET /api/public/impact/bangalore`), `GET /robots.txt` and `GET /sitemap.xml` at the root (reached through the web origin like showcase's `/s/`, proxied by Vite `^/impact/`, `/robots.txt`, `/sitemap.xml`). Totals come from `deeds.service.monthly_impact` (current IST month over `status='verified' AND counts_for_points`, excluding `referral` credits; `verified_deeds`, `people_helped = SUM(COALESCE(beneficiaries_count,1))` — beneficiaries reached, not deduplicated people — and `active_areas`); aggregate-only, no identities/deeds/ids. Indexing is page-level: `index.html` defaults to `noindex, follow` and only the public pages opt into `index, follow` (the SPA `<Seo>` component for `/` and `/guidelines`; the backend page via `<meta>` + `X-Robots-Tag`), so profiles, deeds and leaderboards are never indexed. The sitemap lists only `/`, `/guidelines`, `/impact/bangalore`, absolute against `GD_WEB_BASE_URL`. No migration. It may import only `app.core` and `deeds.service`.

**Event flow:**
1. A service calls `emit(session, SomeEvent(...))` in the same transaction as its change. This writes an `outbox_events` row.
2. The worker's periodic `core.dispatch_outbox` (every 5 s) enqueues one `core.handle_event` job per subscribed handler.
3. `run_handler` records `(event_id, handler)` in `processed_events` in the handler's transaction, so retries are idempotent.
4. Subscribe with `@subscribe(EventClass)` in a module's `handlers.py`. Events subclass `DomainEvent` with a unique `event_type`.

**Append-only data:** `audit_log`, `config_versions`, `verification_events`, `deed_revisions`, `photo_decisions` and `comment_decisions` (and, from M4, `points_ledger`, `impact_evaluations`, `month_finalizations` and `ai_tiebreak_shadow`; and, from M5, `flag_case_users`, `flag_case_deeds`, `flag_case_decisions`, `flag_case_deed_outcomes`, `flag_rejections_sent`, `score_overrides` and `concentration_signals`; and, from M6A, `explanation_reminders`; other M5 tables allow only set-once columns) reject UPDATE and DELETE through the `forbid_modification()` trigger. Corrections are written as new reversal rows.

**Migrations:** Alembic migrations are written by hand or autogenerated and then reviewed. Migration `0001` installs PostGIS and Procrastinate's schema. When upgrading Procrastinate, add its migration SQL in a new Alembic revision.

**Tests:**
- The `session` fixture wraps each test in a transaction that is rolled back (`join_transaction_mode="create_savepoint"`), so code under test may commit. The `client` fixture overrides `get_session` with that session.
- `tests/identity/conftest.py` has a stricter `client` that rolls back a failed request's work, as the real app does. Commit any setup data before calling the API.
- Rate limits use a fresh in-memory limiter per test (autouse `rate_limiter` fixture). To change a limit in a test, publish a config version (`publish_limits` in `tests/identity/helpers.py` and `tests/deeds/helpers.py`); never patch settings.
- SMS and OAuth are faked through dependency overrides. Read OTP codes from `ConsoleSmsProvider.sent`.
- Object storage: `tests/media/conftest.py` and `tests/feed/conftest.py` override `get_storage` with a fresh `MemoryStorage`; never call a real store in unit tests. Tests against real storage (SeaweedFS locally, or a GCS test bucket) run only when `GD_TEST_STORAGE_URL` is set (see Commands and `tests/test_storage_integration.py`).
- Concurrency tests (`tests/deeds/test_*concurrency.py`) use committed data in separate sessions and an `asyncio.Barrier` so both callers really overlap; their fixtures clean up afterwards.

**Frontend:**
- **Layout:** `src/app` (routes, layout, route guards `RequireAuth`/`RequireOnboarded`), `src/features/<feature>` (M3 adds `feed`, `media` and `admin`) (pages, components and their tests), `src/components/ui.tsx` (shared UI).
- **API client:** `src/lib/api.ts`. All calls go to `/api/...`, with the access token held in memory. A 401 triggers one shared refresh, using `navigator.locks` across tabs, then a single retry. Every request sends an `X-Device-Id` header.
- **State:** server state uses TanStack Query. The signed-in user is the `['me']` query, provided by `features/auth/AuthProvider`.
- **Test helpers:** `src/test/utils.tsx` has a fetch mock keyed by method and path, plus `renderApp`.

## Gotchas

- **Settings default to production and refuse unsafe values** (dev secret, insecure cookies, console SMS, `*`/http CORS). Running locally needs `GD_ENV=development` and `GD_COOKIE_SECURE=false`. docker-compose sets them; for running outside Docker, copy `backend/.env.example` to `backend/.env`. Tests set `GD_ENV=test`.
- Locally, OTP codes appear in the API log: `docker compose logs api | grep "DEV SMS"`.
- Locally, emails (M6B) are logged by the console provider, not sent: `docker compose logs api worker | grep "DEV EMAIL"`. Production uses `GD_EMAIL_PROVIDER=smtp` with `GD_EMAIL_FROM` and `GD_SMTP_*` (Amazon SES SMTP), plus `GD_SES_SNS_TOPIC_ARN` for the bounce/complaint webhook; production refuses the console provider or missing SMTP creds. SPF/DKIM/DMARC on the sending domain are a deploy-time DNS task.
- The Google sign-in button appears only when `GD_GOOGLE_CLIENT_ID` is set in the root `.env` (docker-compose passes it to the API). Setup steps are in `docs/SETUP-GOOGLE-SIGNIN.md`.

- On Windows, psycopg's async mode needs a selector event loop. `alembic/env.py` and `tests/conftest.py` already handle this. Do the same in any new entry point that runs asyncio on Windows.
- The local directory `backend/alembic/` has the same name as the `alembic` package. Ruff is configured to treat `alembic` as third-party.
- **Object storage (photos):** all access goes through `app/core/storage.py` (S3-compatible API). In docker-compose it is **SeaweedFS** (`storage` on `127.0.0.1:8333`, dev keys in `infra/seaweedfs/s3.json`; the one-shot `storage-init` creates bucket `gooddeeds-media` and its CORS rules for `http://localhost:5173`). The API and worker call `storage:8333`; URLs signed for browsers use `127.0.0.1:8333` (`GD_STORAGE_PUBLIC_ENDPOINT_URL`). Docker publishes `db` and `storage` on 127.0.0.1 only, so host-side URLs use `127.0.0.1`, not `localhost` (which can resolve to `::1` first and stall); the web app stays at `http://localhost:5173`. Production target (not configured yet): Google Cloud Storage `asia-south1` through its XML API with HMAC keys; switching provider is a settings change. The bucket is private: images are served only through short-lived signed URLs.

## Claude Code hooks

Project hooks are in `.claude/settings.json`, and the scripts are in `.claude/hooks/` (Node). They only load when Claude Code is started in this folder.
- **PreToolUse `guard.mjs`:**
  - denies reading `.env` and other secret files, and printing environment variables;
  - asks before any push, any destructive git or delete command, any DB-destructive command (`down -v`, `alembic downgrade`, DROP/DELETE/TRUNCATE…), edits to existing migrations, lockfiles, CI or the hooks themselves;
  - never auto-approves.
- **PostToolUse `format-lint.mjs`:** runs ruff or prettier and oxlint on the edited file only.
- **Stop `validate.mjs`:** checks the changed code only, using lint, mypy/tsc, related pytest/vitest and the Vite build.
  - It is skipped when nothing changed, when the changes already passed, or while background agents are running.
  - It blocks once on failure.
  - The full test suite stays in CI.
- **SessionStart / PreCompact:** load and preserve the project status (milestone, open PO questions, git, standing rules). State lives in the gitignored `.claude/state/`.

## Specialist subagents

Project subagents live in `.claude/agents/`. For each roadmap milestone:
1. **architect** designs the milestone and writes a task list with an owner for each task.
2. **database-specialist** handles schema changes and migrations. **backend-developer** and **frontend-developer** build the features, in parallel where the task list allows.
3. **qa-engineer** tests the PRD rules, including boundaries and abuse cases.
4. **security-reviewer** reviews read-only, before the milestone is committed.
5. **architecture-diagram** updates the draw.io diagrams in `docs/architecture/` after the security review, before product-owner review.

The main session coordinates: it hands tasks to agents, checks their reports, and asks the product owner for review before the next milestone. AI-specialist and DevOps agents will be added when AI scoring (M4) and deployment work begin.
