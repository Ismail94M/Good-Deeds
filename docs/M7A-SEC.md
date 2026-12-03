# M7A — Referral as a Verified Deed: security review

**Scope:** the M7A referral surface — capture at sign-up (`identity`: `ref`, `MemberReferred`,
`GET /users/me/referral`, `GET /referrals/preview`), the credit + reversal (`deeds/_referral.py`,
handlers), the scoring integration (`scoring/_ledger.py` referral exemptions), the feed guard
(`feed/_projection.py`), the `referrals` table and the `referral` config, and the invite UI
(`features/referral`). Reviewed on branch `m7a-referral`.

**Method:** threat-modelled against the design's safeguards (docs/M7A-DESIGN.md §7), with the PO's
decision that referral Verified Deeds are **fully prize-eligible** (D-M7A-1) — which is what makes
the anti-farming items below load-bearing — then read the implementation and its tests.

**Verdict: 0 high, 0 medium, 3 low.** The self-referral, duplicate-credit, independence,
reversal and privacy invariants are enforced in code and pinned by executable tests. The low
findings are residual hardening and operational notes; none breaks an invariant.

---

## Invariants verified (no findings)

- **No self-referral.** `MemberReferred` is emitted only when the `ref` handle resolves to an
  active, non-system account that is not the new invitee (`identity._capture_referral`), and
  `referrals` has a DB `inviter_user_id <> invitee_user_id` check. Backed by `phone_history`'s
  one-phone-number-one-account-ever rule, so the same person cannot re-register as their own
  invitee. Pinned by `tests/identity/test_referral.py` and the `not_self` constraint.
- **Credit at most once per invitee.** `referrals.invitee_user_id` is UNIQUE; `store_referral`
  is `ON CONFLICT DO NOTHING`; `credit_for_first_deed` takes the pending referral `FOR UPDATE` and
  flips it to `credited`, so a second qualifying deed finds no pending referral. Pinned by
  `test_credited_only_once_per_invitee` and `test_store_referral_is_once_per_invitee`.
- **Independence.** The qualifying deed's reporter must not be the inviter
  (`require_independent_reporter`), so an inviter cannot witness their own invitee's first deed to
  mint credit; the referral stays pending for a genuinely independent later deed. Pinned by
  `test_no_credit_when_inviter_is_the_witness`.
- **Reversal.** If the invitee's qualifying deed is withdrawn/rejected, the credit deed is withdrawn
  and the inviter's points + prize rank reverse through the normal `reconcile_deed` net-per-deed
  machinery; the referral returns to pending. Pinned by `test_reversal_returns_referral_to_pending`.
- **Prize-rank fairness despite full eligibility.** The referral deed is awarded by the normal
  scoring path, but its shared system reporter is neutralised: no pair dampening (not a colluding
  pair), no system-reporter award, and a **null counterpart** so it stays out of reporter
  concentration and the distinct-reporter tie-break. The doer daily cap still applies (a natural
  per-day limit), and `prize_rank_monthly_cap` can keep excess referral credits out of prize rank
  while still counting them for the total. Pinned by the ledger assertions in
  `test_credit_on_first_independent_deed`.
- **No contributor exposure.** The credit deed's reporter is the non-loginable "Good Deeds" system
  account, so the invitee never appears on the record; the referral deed is never published to the
  feed or the map (`sync_post` skips `referral`-method deeds and the deed has no area); the
  `referral` events carry ids only; and `GET /referrals/preview` returns only the inviter's public
  name. The system account is excluded from handle lookups. Pinned by
  `test_referral_deed_is_never_in_the_feed` and the architecture tests.
- **Enabled gate + boundaries.** The whole feature is gated by `referral.enabled`; referral logic
  lives in `deeds` (credit) and `identity` (capture), `scoring` is unchanged in its imports, and no
  module imports `feed`. Pinned by `test_disabled_config_skips_credit` and
  `tests/test_architecture.py`.

---

## Low findings

**SEC7A-L1 — Safeguards depend on runtime config.** `require_independent_reporter`,
`block_credit_on_shared_device` and `prize_rank_monthly_cap` are runtime config. A careless publish
(all off, cap 0) would weaken the anti-farming posture. *Recommendation:* add floor validators to
`ReferralConfig` (keep `require_independent_reporter` and `block_credit_on_shared_device` true, a
sane `prize_rank_monthly_cap` in production). Accepted for v1 (shipped with safe defaults).

**SEC7A-L2 — Referral farming into prize rank is only bounded, not impossible (D-M7A-1).** Because
referral deeds are fully prize-eligible, a determined actor who recruits real people who each
complete a genuine third-party-witnessed deed earns real prize-rank points. This is intended
("you brought active contributors"), and fake invitees are expensive (one phone → one account ever,
a real independent deed required, shared-device withholding). *Recommendation:* set a production
`prize_rank_monthly_cap`, and consider a referral-ring signal mirroring `scoring._concentration` if
abuse appears. Residual, low.

**SEC7A-L3 — Shared-device is a weak signal.** `block_credit_on_shared_device` compares
client-supplied device hashes, which a motivated farmer can avoid with distinct devices. It is one
layer among several (phone uniqueness, independence, cap), not the only one. Noted; no change for v1.

---

## Pentest (focused manual, 2026-12-03, against the running stack)

Probed the HTTP surface M7A adds. Result: **1 bug found and fixed, 1 accepted, rest clean.**

- **PT-M7A-1 (fixed) — `GET /referrals/preview?ref=%00…` returned 500.** The public preview passed
  `ref` straight into a handle query, and a NUL byte (PT-002 class) crashed the request.
  **Fixed:** `_resolve_referrer` now routes through `get_user_by_handle`, which guards NUL / lone
  surrogates and excludes the system account, so a hostile `ref` is a clean 404. Pinned by
  `test_preview_handles_hostile_ref_cleanly`. (Sign-up's `ref` was already `_safe_text`-validated →
  422.)
- **PT-M7A-2 (accepted) — `/referrals/preview` is public and unthrottled.** Consistent with the
  existing unauthenticated `GET /users/{handle}` public-profile endpoint, which has no rate limit
  either; the preview exposes no more than a public display name (handles are already enumerable).
  Not a new exposure; broader public-read throttling is a platform-wide decision, not M7A-specific.
- **Clean:** SQLi in `ref` → 404 (parameterized), overlong `ref` → 404 / 422, bad percent-encoding
  → 404, the "Good Deeds" system account is hidden (`/referrals/preview?ref=good-deeds` → 404),
  `/users/me/referral` is auth-gated (401 without / bad token) and returns only the caller's own
  link (no IDOR), and sign-up `ref` NUL/overlong → 422. No account-takeover or framing vector:
  attributing a referral to someone only ever grants *them* a deed (and only if the invitee does a
  real third-party-witnessed deed), and referral deeds carry a null counterpart so they never feed
  fraud concentration against anyone.

## Notes
- No PII, coordinates or free text in the `referral`/`MemberReferred` events (ids only).
- The referral credit deed has no location, so it attributes to the inviter's city region (O1,
  city-level), never a ward — a referral is not tied to a place.
- Personal points stay private (D69 unchanged); the referral only adds a Verified Deed + its
  normal points to the inviter's own totals.
