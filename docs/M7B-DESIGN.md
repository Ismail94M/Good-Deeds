# M7B — In-person Invitations (QR)

**Status:** design / implementation plan, awaiting PO build approval. Branch `m7b-invitations` off
`main` (7d73ad0, M7A merged). Builds on M7A (referral-as-a-Verified-Deed).

**Product principle (PO):** *inviting someone should take seconds, not minutes. A new member never
waits for the inviter, and referral growth must never be confused with verified community impact.*

## 1. Goal

An inviter taps **"Recognise someone new"** and shows a QR that rotates every 30s. A stranger scans
it with their ordinary camera, lands on a public registration page, registers + verifies their
phone, and is **immediately a full member**. The referral is recorded **awaiting the inviter's
confirmation**; the inviter gets one in-app prompt and, in a lightweight bottom-sheet, confirms (and
*optionally* describes a good deed). Referral **credit** (the M7A Verified Deed, earned when the
newcomer later does their own first independent deed) is unlocked only once the inviter confirms.

## 2. PO decisions (2026-12-03)

- **D-M7B-1 — single-use = one registration per 30s token-window** (consume once; replayed / expired
  / already-consumed tokens rejected; concurrent scans handled atomically).
- **D-M7B-2 — frictionless confirmation:** the newcomer is a full member at once and is never
  restricted waiting for the inviter; the referral **credit** is held at `AWAITING_CONFIRMATION`
  until the inviter confirms; **7-day** configurable expiry; decline/expire → no credit.
- **D-M7B-3 — signed single-use `invite_token`** (not the bare `ref=handle`): preserves in-person /
  windowed / single-use provenance. M7A's `/join?ref=handle` link stays for remote invites.
- **D-M7B-4 — detection:** hard guards **and** an admin-review suspicious-invitation detector.
- **D-M7B-5 — referral credit and deed recognition are separate, independently-tracked things.**
  Joining never auto-creates a verified deed and never grants impact/leaderboard points. An optional
  "recognition" description is a *real deed report* that enters the existing verification workflow.

## 3. Audit baseline (what's reused)

- **Rotating QR (`identity/_qr.py`):** token `<short_id>.<window>.<sig>`, HMAC-signed
  (`keyed_hash("qr", …)`), 30s window + 1 grace (~60s validity), `key_version` kill-switch. Pure and
  generic — reusable with a **new purpose prefix** and its own config namespace. `scan_url =
  {web_base}/scan/{token}` is the exact camera→browser pattern.
- **Registration (`identity.register_with_password`, `/auth/signup`):** verify-first, 202, no
  session; `SignupRequest` already carries the M7A `ref`. The same hook threads an extra field to
  `_capture_referral`.
- **Phone verify (`/users/me/phone/start` + `/verify`):** OTP; `PhoneHistory` PK =
  one-phone-number-per-account-ever (the anti-farming backbone). `onboarding_status` =
  adult + consents + verified phone.
- **M7A linkage:** `MemberReferred` → `deeds.store_referral` → `referrals` row (unique per invitee)
  → `credit_for_first_deed` on the invitee's first independent deed. `credit_for_first_deed` already
  only credits an eligible status, so a new pre-eligible status blocks credit for free.
- **Notifications:** rows are written by handlers via `_write.notify(Notice(...))`; add a
  `NotificationKind` + a handler. Nothing subscribes to `MemberReferred` today.
- **Fraud:** detectors (reciprocal/ring/shared_device) fire on `DeedVerified`; `shared_device`
  reads `deeds.doer_witness_device_clusters` (hashes stay in deeds, D95). A new detector = a file +
  a `DETECTORS` entry + a `detectors_enabled` key; a signup/invite trigger needs an event from an
  allow-listed module (deeds/identity/scoring).

## 4. The flow (end to end)

1. **Inviter → "Recognise someone new":** frontend calls `GET /invite-qr` (auth) → the inviter's
   rotating `invite_token` + `refresh_after_seconds` (reuses `_qr`, new `invite-qr` purpose +
   `invite_qr` config). The screen renders the QR and refreshes every 30s.
2. **Stranger scans → `/invite/{token}`** (public, logged-out page, like `/s/{code}`). The page
   resolves the token (`GET /invite/{token}/preview` → inviter's public name, or 404/expired) and
   shows the sign-up form, carrying the raw `invite_token`.
3. **Register:** `POST /auth/signup` with `invite_token` (new optional field, server-resolved via a
   new `resolve_invite_token` → inviter id). On success the token-window is **consumed once**
   (atomic), and an `AWAITING_CONFIRMATION` referral row is recorded. Verify-first (202).
4. **Phone verify + onboarding:** the newcomer verifies email + phone (existing flow) and is a full
   member. **Welcome screen:** "Welcome to Good Deeds! You joined through **{inviter}**'s
   invitation."
5. **Inviter prompt:** on the awaiting referral, deeds emits `ReferralAwaitingConfirmation`;
   notifications writes **one** `INVITE_CONFIRM` row (deduped) to the inviter.
6. **Inviter confirms (bottom-sheet):** `POST /referrals/{id}/confirm` (or decline). Confirm →
   status `CONFIRMED` (atomic, idempotent). Optional `description` → a **separate** deed report
   (§6). The inviter returns straight to the QR screen and can keep inviting.
7. **Credit (unchanged M7A, now gated):** when the newcomer later completes their first independent
   verified deed, `credit_for_first_deed` (status must be `CONFIRMED`) creates the inviter's M7A
   referral Verified Deed, once.

## 5. State machine (referrals)

Extend `ReferralStatus` to the PO's vocabulary; **confirmation lifecycle** on `status`, **credit**
tracked separately by `credit_deed_id`/`credited_at` (D-M7B-5):

- `AWAITING_CONFIRMATION` → `CONFIRMED` (inviter confirms) | `DECLINED` (inviter declines) |
  `EXPIRED` (7-day sweep). `DECLINED`/`EXPIRED` are terminal (can't be confirmed; idempotent).
- A **link** referral (M7A, remote) is created directly `CONFIRMED` (no confirmation needed) — a new
  `source` column (`link` | `qr`) distinguishes them; **backward-compat migration** maps existing
  `pending`→`confirmed`, `credited`→`confirmed` (credit already recorded in `credit_deed_id`).
- `credit_for_first_deed` now requires `status = CONFIRMED AND credit_deed_id IS NULL`. Reversal on
  withdraw/reject clears `credit_deed_id` (stays `CONFIRMED`, re-creditable), as today.
- New columns on `referrals`: `source`, `confirmed_at`, `declined_at`, `expires_at`,
  `recognition_deed_id` (the optional §6 deed, independent of `credit_deed_id`).

## 6. Recognition note (optional) — **DECIDED (PO): note only, no deed**

When the inviter confirms, the bottom-sheet offers an **optional** recognition — a **note**, not a
deed:
- a **generic dropdown** of simple predefined options (e.g. "Helped someone", "A kind neighbour",
  "A friend I trust", "Met at an event", "Other"), and/or
- an **optional free-text** appreciation/description.

The inviter may pick a generic option, write custom text, both, or skip. The note is **saved on the
referral/confirmation** (new nullable `recognition_kind` + `recognition_note` columns). It
**does not create a deed, does not verify anything, and awards no impact/referral points.** To
formally report a good deed, the inviter uses the existing **Record-a-deed** flow and scans the
newcomer's QR — all existing verification/fraud/scoring rules stay unchanged. This keeps "referral
growth" strictly separate from "verified community impact" (D-M7B-5), with zero new
deed-verification surface.

## 7. Security & abuse (D-M7B-1, D-M7B-4)

- **Single-use/replay:** the `(inviter, token_window)` is consumed exactly once at registration (a
  new unique row + atomic insert/`ON CONFLICT`); replayed or expired (> ~60s) tokens → rejected;
  concurrent scans resolve to exactly one via the unique constraint. `key_version` kill-switch.
- **Rate limits:** keyed on **IP + inviter short_id/token** (the scanner has no account yet), plus
  the existing per-IP signup limit.
- **One phone per account ever** (`PhoneHistory`) blocks a single device/SIM farming invitees.
- **Confirmation gate** stops a stray/off-screen scan from crediting a stranger.
- **Suspicious-invitation detector (new):** a `fraud/detectors/` plug-in backed by a new
  `deeds` cluster read (bursts of invite registrations sharing a device/IP for one inviter in a
  window; hashes stay in deeds, D95) → opens an **admin-review case only** (PO principle 1, changes
  nothing automatically). Plus credit-time shared-device withholding (reuse M7A's).
- Existing verification/fraud/moderation safeguards for the optional recognition deed are untouched.

## 8. Config — new `invite_qr` namespace (migration-seeded)
`enabled`, `window_seconds` (30), `grace_windows` (1), `confirm_expiry_days` (7),
`rate_scan_ip`, `rate_register_ip`, `rate_register_inviter`, plus the suspicious-invitation detector
thresholds in the `fraud` config (`detectors_enabled.suspicious_invitation`, window/min-cluster).

## 9. Module boundaries
- **identity:** `invite-qr` token mint/resolve (`GET /invite-qr`, `resolve_invite_token`), the public
  `/invite/{token}/preview`, the `invite_token` field on sign-up → `_capture_referral` with
  provenance. Reuses `_qr`.
- **deeds:** owns `referrals`; adds `source`/confirmation columns + states, the consume-once record,
  `confirm_referral`/`decline_referral`/expiry sweep (`POST /referrals/{id}/confirm|decline`),
  emits `ReferralAwaitingConfirmation`, the optional recognition deed (O1), and the new cluster read.
- **notifications:** `INVITE_CONFIRM` kind + handler on `ReferralAwaitingConfirmation` (one row,
  deduped) → deep-links to the confirm sheet.
- **fraud:** the new suspicious-invitation detector (reads deeds, opens a case).
- **scoring:** unchanged (credit still flows through the M7A path; recognition deeds follow normal
  scoring only once verified).
- Architecture-test allow-lists updated for any new events/subscriptions.

## 10. Frontend
- "Recognise someone new" screen: rotating QR (reuse `QrImage` + the 30s refresh clock),
  easy to reach (from the invite entry / Profile).
- Public `/invite/{token}` registration page (logged-out) with the inviter preview + sign-up,
  carrying the token; welcome screen naming the inviter.
- The inviter's lightweight confirm **bottom-sheet** from the notification (name, optional
  description, **Submit recognition** / **Skip for now**), primary-button styling, returns to QR.
- A "pending invitations" surface so multiple awaiting referrals are visible/confirmable.

## 11. Task list (on approval)
1. **DB/migrations:** `invite_qr` config; `referrals` new columns + states + constraints + the
   consume-once uniqueness; backward-compat status migration; detector config.
2. **identity:** invite-qr mint/resolve, public preview, `invite_token` on sign-up + capture
   provenance.
3. **deeds:** states + confirm/decline/expiry + `ReferralAwaitingConfirmation` + recognition deed
   (per O1) + cluster read; gate `credit_for_first_deed` on `CONFIRMED`.
4. **notifications:** `INVITE_CONFIRM` kind + handler.
5. **fraud:** suspicious-invitation detector.
6. **frontend:** QR screen, public registration page, welcome, confirm bottom-sheet, pending list.
7. **tests** (per PO §9): QR register, expired/replayed/concurrent, instant full membership,
   notification, recognition submit/skip, multiple invitees/pending, confirm/decline/expiry,
   duplicate-confirm prevention, exactly-once credit, credit-vs-impact separation, existing
   fraud/verification intact. (Run suites **sequentially** — memory-constrained machine.)
8. **docs/SEC:** `docs/M7B-SEC.md` + focused pentest before any push.

## 12. Decisions (resolved, PO 2026-12-03)
- **O1 → recognition is a NOTE only** (generic dropdown + optional custom text), saved on the
  confirmation; no deed, no verification, no points (see §6).
- **O2 → confirmation applies to QR/in-person referrals only**; M7A link referrals stay
  auto-`CONFIRMED` (`source = link`).
- **O3 → 7-day configurable expiry, re-invite allowed** (an `EXPIRED`/`DECLINED` referral is
  terminal, but the invitee may receive a fresh referral row if invited again — the once-per-invitee
  unique constraint is relaxed to once-per-*active* referral).

Note (O3 impact): `referrals.invitee_user_id` is UNIQUE today. To allow re-invite after
expiry/decline, replace it with a **partial** unique index on `invitee_user_id WHERE status IN
('awaiting_confirmation','confirmed')` so only one *active* referral per invitee exists at a time.
