# M6B — Cloud Integration: Email (design)

**Status:** Revision 1. **All 12 M6B questions answered by the PO on 2026-12-01** (decisions D137–D148; decision log in §12). Nothing is built yet — this document is for PO approval before the build.

M6B is scoped to **email only**. Browser push (FCM) is explicitly deferred to a later milestone (D138). Production object storage (GCS) stays out — it is a deploy-time settings change on the existing `core/storage.py` abstraction (D139). This keeps M6B a single coherent milestone: *give the notifications that M6A already produces a real email delivery channel, and close the two M1-deferred email items (email verification, password-changed email).*

The design builds directly on M6A: a notification **row** already exists for each recipient (`notifications` table, `docs/M6-DESIGN.md`). M6B adds **delivery beside the row** without changing M6A's notification tables (D105 held) — it reads the same events/rows and sends email for the eligible ones.

Security review will be `docs/M6B-SEC.md` (owner: security-reviewer), before PO review.

---

## 0. Scope

### In scope
- **`core/email.py`** — a provider interface (`EmailProvider` protocol), `console` provider for development, `smtp` provider for production. Amazon SES (Mumbai, `ap-south-1`) over SMTP (D137). Swappable by settings, exactly like `core/sms.py`.
- **`notification_deliveries`** table + a `notifications.send_email` worker job: claims due rows with `SKIP LOCKED`, renders a template, sends via the provider, records the result, retries with backoff, honours a per-recipient daily cap (D142, D146).
- **Email verification** for password accounts: single-use hashed link, 24 h TTL; Google sign-ins are verified implicitly (D140, D144, D148).
- **Password-changed email** off the existing M6A `PasswordChanged` event (D140).
- **Email categories + per-category opt-out**, signed one-click `List-Unsubscribe` in every non-transactional email; Account & safety email is mandatory (D143).
- **SES bounce/complaint handling**: an inbound SNS webhook feeds an `email_suppressions` list; also suppress after N consecutive hard failures (D145).
- **Which kinds email, by default** (D141) — mapped to M6A kinds in §4.
- English-only templates, structured so a locale can be added later (D147).

### Out of scope (deferred)
- **Browser push / FCM**, service worker, web app manifest, quiet hours, push caps (D138) — its own later milestone.
- **GCS / production object storage** (D139) — deploy-time settings change.
- Any change to M6A notification tables, grouping rules, or in-app behaviour (D105).
- Marketing/digest email, multi-language email, SMS changes.

---

## 1. Decisions (M6B)

| ID | Decision | Why | Source |
|---|---|---|---|
| D137 | **Email via Amazon SES (Mumbai, `ap-south-1`) over SMTP**, behind a `core/email.py` provider interface (`console` dev / `smtp` prod). Provider changes by settings. | Cheap, region-local, SMTP keeps it swappable; mirrors `core/sms.py`. | PO 2026-12-01, M6B-1 |
| D138 | **M6B is email-only.** Browser push (FCM) deferred to a later milestone. | Smaller, reviewable milestone; fastest launch value. | PO, M6B-2 |
| D139 | **Object storage stays SeaweedFS in M6B.** GCS is a deploy-time settings change on `core/storage.py`. | Keeps M6B about delivery, not infra ops. | PO, M6B-3 |
| D140 | **Include email verification** (single-use hashed link, 24 h) **and the password-changed email** (off M6A `PasswordChanged`). | Closes M1 deferred/security items while email infra is built. | PO, M6B-4 |
| D141 | **Email-by-default set:** *always* password-changed + email verification; *opt-out* recognitions-of-you, review/decision updates, Kindness Hero title, moderation removals. All other in-app kinds stay in-app only. | Useful inbox, not noisy. | PO, M6B-5 |
| D142 | **Immediate send, reusing M6A grouping + daily cap** so bursts collapse into one email. | Reuses existing logic; avoids email floods. | PO, M6B-6 |
| D143 | **Per-category email opt-out + signed one-click `List-Unsubscribe`** on every non-transactional email; **Account & safety email is mandatory** (cannot be disabled). | Standard, compliant, respects the user. | PO, M6B-7 |
| D144 | **Email verification gates only non-transactional email** (we send recognition/review/title/moderation email only to verified addresses); verification & account-safety email always send. **Google sign-ins count as verified.** Never blocks in-app product actions. | Low friction; protects sender reputation. | PO, M6B-8 |
| D145 | **SES bounce/complaint SNS webhook → `email_suppressions`**, plus suppress after N consecutive hard failures. | Protects SES reputation; required for durable sending. | PO, M6B-9 |
| D146 | **Send job: per-recipient daily email cap (config) + exponential-backoff retries, max attempts**, all recorded in `notification_deliveries`. | Prevents over-emailing; resilient. | PO, M6B-10 |
| D147 | **English only**, templates locale-ready. | Matches the app; no translation now. | PO, M6B-11 |
| D148 | **Existing accounts start unverified with an in-app prompt**; Google accounts auto-verified. | Correct, low friction; only gates non-transactional email until verified. | PO, M6B-12 |

### Derived design decisions (architect; please confirm in review)
| ID | Decision | Why |
|---|---|---|
| D149 | **Email categories are their own small set, not the 5 in-app categories 1:1:** `account_safety` (locked, mandatory), `recognition`, `reviews`, `moderation`. An email is sent iff the kind is email-eligible (§4) **and** its email category is on (or locked). | The in-app `account` category mixes always-email kinds (password-changed, moderation) with never-email kinds (badge, photo-kept), so a separate, purpose-built email-preference set avoids forcing unwanted title/badge emails and keeps opt-out honest. |
| D150 | **No new PII at rest.** `notification_deliveries` stores the recipient `user_id`, kind, category, status and timestamps — **never** the rendered subject/body or the email address. The address is read from `users` at send time; the body is rendered at send time from ids, exactly as in-app text is (M6A pattern, D101). | Keeps the delivery log safe and keeps D101 (no review details/other people in member-facing text) intact for email. |
| D151 | **One email = one in-app notification group.** The send job is driven off the committed in-app notification (grouped) row, so grouping/caps/mutes/"deed no longer available" all come for free and stay consistent with the bell. | Reuses M6A; a muted deed or an unavailable deed never emails. |

---

## 2. Architecture

- **`core/email.py`** (new): `EmailProvider` protocol with `send(message: EmailMessage) -> ProviderResult`. `ConsoleEmailProvider` (dev; writes to log like `ConsoleSmsProvider`, asserts no send in prod). `SmtpEmailProvider` (prod; aiosmtplib over TLS to SES SMTP endpoint, STARTTLS/465, SMTP creds from settings). Chosen by `GD_EMAIL_PROVIDER` just as SMS is. Dev/unsafe values refused in production (settings pattern).
- **Module ownership.** Email delivery for notifications lives in the **notifications** module (new `_email.py`, a `notifications.send_email` job, the delivery table, suppression table, unsubscribe endpoints). Email **verification** lives in **identity** (it owns accounts, tokens, `token_version`): new `_email_verify.py`, endpoints under `/api/auth`, a `EmailVerificationRequested` → notifications sends it. This respects the module boundary rule (a module imports only `app.core` and another module's `service.py`; cross-module via events).
- **Bounce webhook.** A small inbound endpoint (in notifications' `router.py` or a dedicated `root_router` like showcase's `/s/`) receives SES → SNS notifications, verifies the SNS signature, and writes `email_suppressions`. No auth cookie; security by SNS signature verification + topic ARN allow-list (§10).
- **No new module.** Everything fits identity + notifications + core.

---

## 3. Delivery flow

```
domain event (RecognisedYou, MemberReviewUpdate, TitleAwarded, Photo/Comment/AvatarRemoved,
              PasswordChanged, EmailVerificationRequested, …)
   │  (existing M6A handler writes/【groups】 the in-app notifications row, committed)
   ▼
notifications handler (M6B addition): after the in-app row is written, decide email-eligibility:
   • kind ∈ EMAIL_KINDS (§4)                     — is this kind ever emailed?
   • email category on for this user (or locked)  — per-category opt-out (D143/D149)
   • if non-transactional: recipient email verified (D144)
   • recipient not in email_suppressions (D145)
   • per-recipient daily email cap not exceeded (D146)
   → if all pass, INSERT a notification_deliveries row (status=pending) in the SAME txn,
     keyed to the (grouped) notification id so one group = one email (D151).
   ▼
worker job notifications.send_email (periodic, e.g. every 15 s):
   • SELECT … FOR UPDATE SKIP LOCKED  the due pending/failed-retryable rows
   • render subject+body from ids (no stored PII, D150); add List-Unsubscribe header + signed link
   • provider.send(...)  → SES SMTP
   • on success: status=sent, sent_at, provider_message_id; reset failure streak
   • on soft failure: status=pending, attempts++, next_attempt_at = backoff; drop after max_attempts → failed
   • on hard failure (5xx/invalid): status=failed; bump recipient failure streak → maybe suppress (D145)
   ▼
SES → SNS bounce/complaint  →  inbound webhook  →  email_suppressions(address_hash, reason)
   (future sends to a suppressed address are skipped at eligibility time)
```

Grouping/caps/mutes: because the delivery row is tied to the committed in-app (grouped) row, a muted deed/person never creates a delivery, a deed that later becomes unavailable renders the same safe "no longer available" text, and the M6A per-category daily cap already bounds how many rows exist. The **email** daily cap (D146) is a second, per-recipient bound across categories.

---

## 4. Which kinds email (mapping D141 → M6A kinds)

M6A kinds (`NotificationKind`) and their in-app category are in `notifications/models.py`. Email eligibility and email category (D149):

| M6A kind | In-app category | Emails? | Email category | Transactional? |
|---|---|---|---|---|
| `password_changed` | account | **yes** | `account_safety` | transactional (always) |
| *(new)* email verification | — (identity) | **yes** | `account_safety` | transactional (always) |
| `recognised` | about_you | yes | `recognition` | opt-out |
| `title_awarded` | account | yes | `recognition` | opt-out |
| `review_update` | reviews | yes | `reviews` | opt-out |
| `photo_removed` | account | yes | `moderation` | opt-out |
| `comment_removed` | account | yes | `moderation` | opt-out |
| `avatar_removed` | account | yes | `moderation` | opt-out |
| `deed_verified` | about_you | no (in-app only) | — | — |
| `badge_awarded` | account | no | — | — |
| `photo_kept` | account | no | — | — |
| `photo_removed_by_doer` | account | no | — | — |
| `like`, `comment`, `reply`, `follow` | activity | no | — | — |
| `network` | network | no | — | — |

`EMAIL_KINDS` and the kind→email-category map live in code (like `KIND_CATEGORY`), covered by a test that every email-eligible kind has an email category and every `account_safety` kind is locked. The exact "yes" set is config-tunable via `notifications` v2 (§9) so the PO can adjust without a code change, within the code-declared eligible set.

---

## 5. Email verification & password-changed email

- **Verification token:** a single-use, hashed (`core/security` keyed hash, purpose `email_verify`) token, 24 h TTL, stored in `email_verifications` (identity). Link is `GD_WEB_BASE_URL/verify-email?token=…`. Verifying sets `users.email_verified_at`, is idempotent, and rate-limited per IP + per account. Re-request throttled; newest token invalidates older unused ones.
- **Who is verified:** Google sign-ins → `email_verified_at` set at link/first sign-in (Google already verified the address) (D144). Existing password accounts → `email_verified_at = NULL`, an in-app `account_safety` prompt + a "Verify your email" action (D148). New password sign-ups → send a verification email on sign-up.
- **Gating:** only non-transactional email checks `email_verified_at` (D144). No product action is blocked.
- **Password-changed email:** the existing M6A `PasswordChanged` event already writes an in-app `account_safety` row; M6B makes it email-eligible (always, transactional). Fires on every reset/change (PRD §6.1, M1-deferred A26).

---

## 6. Unsubscribe & preferences

- **Model (D143/D149):** `notification_email_preferences(user_id, email_category, enabled)`; a missing row = config default (on). `account_safety` is locked on and the service refuses to disable it (mirrors M6A `ALWAYS_ON`).
- **In-app:** settings expose the three opt-out email categories (recognition, reviews, moderation) as toggles, beside the existing in-app category toggles.
- **One-click unsubscribe (D143):** every non-transactional email carries `List-Unsubscribe: <https-url>, <mailto:>` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click`. The HTTPS URL is a signed token (`core/security`, purpose `email_unsub`, encodes user + category, no login needed) handled by `POST /api/notifications/email/unsubscribe` → sets that category off. A matching `GET` renders a tiny confirm page (no script, strict CSP, like showcase).
- Transactional email (account_safety) has no unsubscribe (it is mandatory and essential).

---

## 7. Data model (new tables)

All timestamps UTC; IST only for day-bucketing the cap. New migration(s) **0036+** (M6A ended at 0034, M6C/showcase at 0035).

- **`notification_deliveries`** — `id`, `user_id`, `notification_id` (the grouped in-app row, nullable for verification which has no in-app row), `kind`, `email_category`, `status` (`pending|sent|failed|skipped`), `attempts`, `next_attempt_at`, `provider_message_id`, `failure_reason`, `created_at`, `sent_at`. No subject/body/address (D150). Unique on `(notification_id, email_category)` to keep one email per group (idempotent with the outbox).
- **`email_verifications`** — `id`, `user_id`, `token_hash` (unique), `expires_at`, `consumed_at`, `created_at`. Set-once columns; append-only-style.
- **`email_suppressions`** — `address_hash` (keyed hash of the email, PK), `reason` (`bounce|complaint|manual|hard_failures`), `created_at`, `source` (`ses_sns|job|admin`). Lookup at eligibility time by hashing the recipient address. Stores a hash, not the address (D150 spirit).
- **`notification_email_preferences`** — `(user_id, email_category)` PK, `enabled`, `updated_at`.
- **`users.email_verified_at`** — **already exists** (migration 0002) and is already populated: OAuth/Google sign-ins with a provider-verified address are set verified at creation (`identity/service.py` register-with-oauth), password sign-ups leave it NULL. So D148/D144 need **no schema change and no data migration** — existing password accounts are already unverified, Google accounts already verified. M6B only reads this column (gating) and writes it on explicit verification.
- **`notification_daily_email_counts`** — `(user_id, ist_day)` → `count`, for the per-recipient email cap (D146), mirroring M6A's `notification_daily_counts`.

---

## 8. Events

M6B adds no member-facing event wording. New/used events:
- `EmailVerificationRequested{user_id}` (identity) — on sign-up, on re-request, and the one-off for existing accounts when they click verify. notifications sends it.
- Reuses existing: `PasswordChanged`, `RecognisedYou`/recognition, `MemberReviewUpdate`, `TitleAwarded`, `PhotoRemoved`/`CommentRemoved`/`AvatarRemoved`. notifications already subscribes for the in-app row; M6B's handler addition creates the delivery row in the same transaction.
- Bounce/complaint is **not** a domain event — it is an inbound SNS webhook writing `email_suppressions` directly (infra, not domain).

---

## 9. Config & settings

**Runtime config (versioned rows, `runtime_config`):**
- `notifications` **v2**: add `email` block — `provider_default_categories` (which email categories default on), `email_kinds` (the tunable eligible subset within the code-declared set), `daily_email_cap`, `send_max_attempts`, `backoff_seconds`, `hard_failure_suppress_threshold`. A full copy of v1 values + the new keys, published by the migration.
- `identity`: new version adding `email_verification_ttl_hours = 24` and verification request rate limits.

**Deployment settings (`core/config`, `GD_*`; refused unsafe in production like SMS/storage):**
- `GD_EMAIL_PROVIDER` (`console|smtp`), `GD_EMAIL_FROM` ("Good Deeds <no-reply@…>"), `GD_EMAIL_REPLY_TO` (optional).
- `GD_SMTP_HOST`, `GD_SMTP_PORT`, `GD_SMTP_USERNAME`, `GD_SMTP_PASSWORD`, `GD_SMTP_STARTTLS` — SES SMTP creds (IAM SMTP user). Secrets; never logged.
- `GD_SES_SNS_TOPIC_ARN` (allow-listed for the webhook), `GD_EMAIL_UNSUB_SECRET` / reuse the keyed-hash secret for signed tokens.
- `GD_WEB_BASE_URL` already exists (used for links). SPF/DKIM/DMARC on the sending domain are a deploy-time DNS task (noted in the runbook, not code).

docker-compose dev sets `GD_EMAIL_PROVIDER=console`. No real email in dev/test.

---

## 10. Security (summary; full review in `docs/M6B-SEC.md`)

- **No leakage (D101/D150):** email bodies are rendered from ids at send time with the same safe templates as in-app; never include review details, case types, other members, coordinates, phone numbers, or free text beyond what M6A already shows. A deed gone unavailable reads "no longer available."
- **Tokens:** verification and unsubscribe tokens are keyed-hashed, single-purpose, expiring (verification) / stateless-signed (unsubscribe); constant-time compare; verification is single-use and rate-limited; unsubscribe only ever turns a category **off** (no escalation).
- **SNS webhook:** verify the SNS message signature against Amazon's cert, require the configured topic ARN, handle `SubscriptionConfirmation` safely (only auto-confirm the allow-listed topic), ignore unknown types. No DB writes before signature passes. Per-IP limit. This is the one unauthenticated inbound endpoint — treat input as hostile.
- **Header injection:** reject CR/LF in any value that reaches a header (subject, address); use the library's message builder, never string-concatenate headers. (Ties to pentest PT-002 input-hygiene theme.)
- **SSRF/open-relay:** provider talks only to the configured SES SMTP host; no user-controlled destination host. We never send to an address we didn't read from our own `users` row.
- **Suppression honoured before every send;** bounces/complaints reduce reputation risk.
- **Rate/volume:** per-recipient daily cap (D146) + verification request throttle; global send concurrency bounded by the worker.
- **Secrets:** SMTP creds via `GD_*`, refused unsafe in prod, never printed (guard hook already blocks env printing).

---

## 11. Task list (M6B)

| ID | Owner | Task | Depends on |
|---|---|---|---|
| DB1 | database-specialist | Migration 0036: `notification_deliveries`, `email_suppressions`, `notification_email_preferences`, `notification_daily_email_counts`, `email_verifications`. (`users.email_verified_at` already exists from 0002 — no change, no backfill.) Review autogen. | — |
| CFG1 | backend-developer | `notifications` v2 + `identity` new version (TTL, email block), published by migration; `RuntimeConfig` subclasses with no defaults. | DB1 |
| BE1 | backend-developer | `core/email.py`: `EmailProvider` protocol, `ConsoleEmailProvider`, `SmtpEmailProvider` (aiosmtplib); settings + prod-safety refusals. | — |
| BE2 | backend-developer | notifications `_email.py`: eligibility logic (§3/§4), delivery-row creation in the in-app handler's txn, `EMAIL_KINDS`/email-category maps + tests. | DB1, CFG1 |
| BE3 | backend-developer | `notifications.send_email` job: SKIP LOCKED claim, render-from-ids, provider send, backoff/attempts, daily cap, suppression check, failure-streak suppression. | BE1, BE2 |
| BE4 | backend-developer | identity `_email_verify.py`: token issue/verify endpoints, `EmailVerificationRequested`, Google auto-verify, existing-account prompt trigger, rate limits. | DB1, CFG1 |
| BE5 | backend-developer | Unsubscribe: signed token, `POST/GET /api/notifications/email/unsubscribe`, `List-Unsubscribe` headers, per-category prefs endpoints; `account_safety` locked. | DB1, CFG1 |
| BE6 | backend-developer | SES/SNS bounce+complaint webhook: signature verify, topic allow-list, subscription-confirm handling, write `email_suppressions`; per-IP limit. | DB1 |
| BE7 | backend-developer | Email templates (English, locale-ready): account_safety (verification, password-changed), recognition, reviews, moderation. Escaped values only; header-injection safe. | BE1 |
| FE1 | frontend-developer | Settings: three email-category toggles beside in-app toggles; "Verify your email" prompt + flow; verify-email landing page; unsubscribe confirm page. | BE4, BE5 |
| QA1 | qa-engineer | PRD/abuse tests: no-leak in email, grouping→one email, muted/unavailable deed never emails, cap + backoff + suppression, verification gating only non-transactional, unsubscribe only turns off, SNS signature required, header-injection rejected. | BE2–BE7, FE1 |
| SEC1 | security-reviewer | `docs/M6B-SEC.md`: read-only review of tokens, webhook, leakage, secrets, rate limits. | all BE/FE |
| DIAG1 | architecture-diagram | Update `docs/architecture/` draw.io with the email delivery path + SNS webhook. | SEC1 |
| DOC1 | DOC | CLAUDE.md (notifications email, identity verification, `core/email.py`, new tables/append-only list, import allow-lists), ROADMAP (M6B done, push deferred), PRD §6.1 (password-changed email, verification). | all |

Backend-developer and frontend-developer tasks parallelise after DB1/CFG1. Push (FCM) is **not** in this list (D138).

---

## 12. Decision log (questions answered 2026-12-01)

| Q | Answer → Decision |
|---|---|
| M6B-1 email provider | Amazon SES (Mumbai) via SMTP → **D137** |
| M6B-2 push scope | Email-only M6B; push deferred → **D138** |
| M6B-3 storage | GCS out of M6B → **D139** |
| M6B-4 M1-deferred email items | Include both (verification + password-changed) → **D140** |
| M6B-5 email kinds | Transactional + recognitions/reviews/title/moderation; social in-app only → **D141** |
| M6B-6 cadence | Immediate, reusing M6A grouping + cap → **D142** |
| M6B-7 unsubscribe | Per-category opt-out + one-click List-Unsubscribe; account-safety mandatory → **D143** |
| M6B-8 verification gating | Gates only non-transactional email; Google = verified; no product-action block → **D144** |
| M6B-9 suppression | SES bounce/complaint SNS webhook + suppression list + failure-count → **D145** |
| M6B-10 caps/retry | Per-recipient daily cap + backoff retries, recorded → **D146** |
| M6B-11 language | English only, locale-ready → **D147** |
| M6B-12 existing users | Start unverified + in-app prompt; Google auto-verified → **D148** |
| architect | Email categories `account_safety`/`recognition`/`reviews`/`moderation` → **D149**; no PII in delivery log → **D150**; one email per in-app group → **D151** |

---

## 13. Deferred to a later milestone
- **Browser push / FCM** (`core/push.py`, `push_devices`, `send_push`, service worker, web manifest, quiet hours 22:00–08:00 IST, daily push cap, minimal lock-screen text). Designed when scheduled.
- **GCS production object storage** (settings change on `core/storage.py`).
- Email localization (Kannada etc.), digest email, marketing email.
