# M7A — Referral as a Verified Deed

**Status:** design, awaiting PO build approval. Branch `m7a-referral` off `main` (a261a09).
**Author:** architect pass after a 3-agent read-only audit (invite/referral surface, deed model &
Verified-Deeds count, scoring ledger & fraud).

## 1. Goal (PO spec, 2026-12-03)

Members can invite unlimited people to **join** Good Deeds. When an invited person completes their
**own first independently-verified deed**, the **inviter** earns **exactly one Verified Deed** — a
real entry that folds into the inviter's existing Verified Deeds count, history, points, impact,
leaderboards and Kindness Hero prize ranking, *just like any other verified deed*. No separate
"People Inspired" metric or category. Each invitee can generate referral credit **once**. No points
for merely sending an invite. Self-referral and duplicate credit are prevented, and existing
verification + fraud safeguards apply.

## 2. Approved decisions (PO, 2026-12-03)

- **D-M7A-1 — Prize ranking: FULLY eligible.** The referral Verified Deed counts toward total
  Verified Deeds, normal points, impact score, leaderboards **and** Kindness Hero — identical to a
  normal verified deed. (PO overrode the "exclude from prize rank" recommendation; this is why §7
  adds referral-specific anti-abuse.)
- **D-M7A-2 — Not in the public feed or on the map.** The referral deed appears only in the
  inviter's own Verified Deeds count + "My deeds" history. It is never published to the feed and
  never appears in geo aggregates/scatter.
- **D-M7A-3 — Reporter is a system account.** A single non-loginable "Good Deeds" system account is
  the reporter/witness on every referral deed (the DB requires a reporter ≠ doer). The invitee's
  identity never appears on the record.
- **D-M7A-4 — Capture via a personal in-person invite link/QR.** The inviter shares a personal
  referral link/QR; the new person opens it and signs up, and we record who invited them.

## 3. Audit baseline (what exists today)

- **No referral concept anywhere** — net-new. Signup (`identity`) captures no "who invited me"; the
  only "invite" is the unrelated per-deed `invites` link (config-off, D17), which attaches a *doer*
  to one witnessed deed and requires an already-onboarded member.
- **The public "Verified Deeds" count is a live row count** of `deeds` where
  `doer_user_id = you AND status = 'verified' AND counts_for_points = true`
  (`deeds.service.verified_deed_count`, also `GET /users/{handle}/deed-counts`). It is **not**
  derived from the points ledger — so a real `deeds` row is the natural way to "fold in".
- **Deed DB invariants:** every deed needs `reporter_user_id` (NOT NULL) and `doer ≠ reporter`; a
  `verified` deed needs `doer_user_id`, `verified_at` **and** `same_act_group_id`;
  `counts_for_points` needs a `same_act_group_id`. `invite_accept`/non-`qr_scan` deeds may have a
  **null location** (no photo/GPS required). Category is a plain string validated against the
  `deeds` config (existing slugs: helping_elderly, animals, environment, food_sharing, road_safety,
  medical_help, **community**, other). The human sentence lives in `description` (String(1000)).
- **`DeedVerified` drives three things at once:** feed/map publication (`feed.sync_post`), scoring
  points/prize-rank (`scoring.reconcile_deed` — the sole ledger writer), and the fraud detector
  sweep. `reconcile_deed` keys off `deed_id` and reads deed state live, so a referral deed scores
  through the *normal* path with no scoring changes.
- **Prize-rank gate:** a doer award is `counts_for_prize_rank` iff the deed is `prize_rank_eligible`
  **and** not under a confirmed-fraud hold. Reversal is automatic: when a deed is
  withdrawn/rejected/held, `reconcile_deed` writes offsetting rows and the net-per-deed
  (`HAVING sum(deed_units) > 0`) board query drops it.
- **Reusable anti-abuse primitives:** `phone_history` enforces **one phone number → one account,
  ever** (strong anti-sybil); `device_hashes`/`ip_hash` clustering (the `shared_device` detector and
  the invite-accept shared-device check); `counterpart_not_self` and once-per-(deed,role) ledger
  guards.
- **Module boundaries (enforced by `tests/test_architecture.py`):** a module imports only
  `app.core` and another module's `service.py`; side effects cross modules via domain events, not
  direct calls. `scoring` may never import `feed`; `scoring`/`showcase` subscribe to an **exact**
  event set (adding a subscription there is a guarded change). Deed creation belongs to `deeds`.

## 4. Architecture

Three seams, each in its owning module, wired by events.

### 4.1 Capture the referral (identity)
- Each member has a stable **referral code** and a shareable link/QR: `GET /me/referral` →
  `{ code, url, qr }` where `url = <web>/join?ref=<code>`. Code lives in a new `referral_codes`
  table (or reuses the `DoerCode` short-id pattern), per user, opaque, stable.
- Public resolve for the join screen: `GET /referrals/preview?ref=<code>` → inviter's public
  display name/handle only (no private data).
- `SignupRequest` gains an **optional** `ref` (referral code). On successful registration, identity
  resolves `ref` → `inviter_user_id`, and emits a new domain event
  **`MemberReferred(inviter_user_id, invitee_user_id)`** in the same transaction. Guards: the code
  must resolve to an active account; `inviter ≠ invitee`; attribution is recorded at most once per
  invitee. Unknown/invalid `ref` is ignored silently (signup still succeeds — neutral, no
  enumeration).

### 4.2 Store the referral graph + create the credit (deeds)
- New table **`referrals`** (owned by `deeds`): `id`, `inviter_user_id`, `invitee_user_id`
  **UNIQUE** (one referral per invitee → credit once), `status` (`pending`|`credited`|`reversed`),
  `created_at`, `qualifying_deed_id` (the invitee's first independent deed), `credit_deed_id` (the
  inviter's referral deed), `credited_at`.
- `deeds` subscribes to **`MemberReferred`** → insert a `pending` `referrals` row.
- `deeds` subscribes to **`DeedVerified`** → *(ignore referral-method deeds to avoid recursion)* if
  the doer has a `pending` referral and this is their **first independently-verified deed**
  (status verified, counted, and **reporter ≠ inviter**), then create the inviter's **referral
  credit deed** and flip the referral to `credited` (store `qualifying_deed_id`, `credit_deed_id`).

**The referral credit deed** (a normal `deeds` row, created only by this path):
- `doer_user_id` = inviter; `reporter_user_id` = the **system account** (D-M7A-3).
- `verification_method` = new enum value **`referral`** (clean gating; alternative: reuse
  `invite_accept`). Location null; no scan; its own singleton `same_act_group_id`.
- `status` = `verified`, `verified_at` = now, `counts_for_points` = true,
  `prize_rank_eligible` = **true** (D-M7A-1).
- `category` = `community`; `description` = *"Invited a new member to Good Deeds, who joined the
  community and completed their first independently verified good deed."*
- Emits `DeedVerified` → `scoring.reconcile_deed` awards the inviter full points + prize rank via
  the normal path (no scoring code change).

### 4.3 Keep it out of the feed/map (feed)
- `feed` already builds a post for every `DeedVerified`. Add a single guard in `feed.sync_post`
  (or the `publish_verified_deed` handler): **skip deeds whose `verification_method = 'referral'`.**
  No feed post ⇒ not in the main feed, profile feed, `listed_deed_ids`, or any geo surface (geo
  reads `listed_deed_ids`; the referral deed also has null `area_id`). The Verified Deeds **count**
  reads the `deeds` table directly, so it still increments.

### 4.4 Region attribution (leaderboards)
- The referral deed has no location, so `deeds.deed_region` falls back to the **city** region
  (`fallback_region_code`). It therefore counts in the inviter's **City** board and city-level
  Kindness Hero, not a specific ward/Area. (Open point O1 below: attribute to the inviter's Area
  instead — we don't store a member's home ward today.)

### 4.5 Reversal
- `deeds` subscribes to `DeedWithdrawn`/`DeedRejected` (it already emits them). If the invalidated
  deed is a referral's `qualifying_deed_id`, withdraw/reject the matching `credit_deed_id`
  → `reconcile_deed` reverses the inviter's points + prize rank automatically; set the referral back
  to `pending` so a genuine *later* first-independent deed can re-credit (keeps "one active credit
  per invitee"). A confirmed-fraud hold on the credit deed flows through the normal hold path.

## 5. Config — new `referral` namespace (seeded by migration, versioned)
- `enabled` (bool) — ship dark, turn on by publishing a version.
- `require_independent_reporter` (bool, default true) — the qualifying deed's reporter must ≠ inviter.
- `block_credit_on_shared_device` (bool, default true) — withhold/flag credit when inviter and
  invitee share a device/IP cluster.
- `prize_rank_monthly_cap` (int) — safeguard: referral credits beyond N per inviter per IST month
  still add to the Verified Deeds total but are minted `prize_rank_eligible = false`. Default set
  high so normal use is "fully eligible" (D-M7A-1) while capping industrial farming.

## 6. System account
- Migration seeds one `users` row: handle `good-deeds` (reserved), display name "Good Deeds",
  `is_system = true` (new flag or a sentinel marker), **no password / cannot sign in**, excluded
  from signup handle choices, people search, follows, leaderboards and public listings. It only ever
  appears as the reporter on referral deeds (reporter rows never count for prize rank), and referral
  deeds are not in the feed, so it is never user-visible.

## 7. Threats & safeguards (sharpened by D-M7A-1 full prize eligibility)

| # | Threat | Safeguard |
|---|--------|-----------|
| T1 | Self-referral | `inviter ≠ invitee` at signup + `phone_history` one-phone-one-account-ever + DB check |
| T2 | Duplicate credit for one invitee | `referrals.invitee_user_id` UNIQUE; credit once; idempotent handler |
| T3 | Inviter verifies their own invitee's first deed to farm credit | **Independence rule**: qualifying deed's reporter ≠ inviter (`require_independent_reporter`) |
| T4 | Fake invitees (sybil) to farm prize rank | one phone → one account ever; each invitee must complete a **real third-party-witnessed** deed; `shared_device` clustering (T5); monthly cap (T6) |
| T5 | Inviter + invitees on shared devices (ring) | `block_credit_on_shared_device`; existing `shared_device`/`ring` detectors on the invitees' real QR deeds |
| T6 | Industrial referral farming tips prizes | `prize_rank_monthly_cap` (excess counts for the total, not prize rank); optional referral-concentration signal mirroring `scoring._concentration` |
| T7 | Invitee's first deed later invalidated | Auto-reversal (§4.5) via `reconcile_deed`; fraud hold flows through |
| T8 | Expose invitee's private info | System-account reporter (D-M7A-3); referral deed not in feed/map; preview exposes only inviter's public name |
| T9 | Referral deed pollutes feed/map/category stats | Not published to feed (§4.3); null area keeps it off geo; `community` category, folded not separate |

## 8. Module boundaries
- **identity**: referral code + `GET /me/referral`, `GET /referrals/preview`, optional `ref` on
  signup, emits `MemberReferred`. Owns the inviter code only.
- **deeds**: `referrals` table, subscribes to `MemberReferred` + `DeedVerified` +
  `DeedWithdrawn`/`DeedRejected`, creates/ reverses the referral credit deed, new
  `verification_method = 'referral'`. Reads `identity.service` only.
- **feed**: one `skip-if-referral` guard in `sync_post`.
- **scoring**: **unchanged** — awards via the normal `DeedVerified → reconcile_deed` path.
- **fraud**: existing detectors unchanged; optional referral-concentration signal is additive.
- New event `MemberReferred` added to the architecture test's allow-lists as needed; `deeds`
  subscribing to its own `DeedVerified` guards against recursion by ignoring `referral`-method deeds.

## 9. Open points for PO (non-blocking; I'll default as noted unless you say otherwise)
- **O1 — Leaderboard level.** Referral deeds attribute to the inviter's **City** (no home ward is
  stored). Accept city-level, or should a referral also lift the inviter's **Area** rank (needs a
  policy for which ward to attribute, e.g. the inviter's most-active ward)? *Default: city-level.*
- **O2 — `verification_method`.** Add a dedicated `referral` enum value (cleaner), vs. reuse
  `invite_accept`. *Default: new `referral` value.*
- **O3 — Re-credit after reversal.** If the qualifying deed is invalidated, allow a later genuine
  deed to re-credit (referral → `pending`), vs. burn the credit permanently. *Default: allow
  re-credit.*

## 10. Decision log
- D-M7A-1 prize-eligible (PO), D-M7A-2 not-in-feed (PO), D-M7A-3 system reporter (PO),
  D-M7A-4 link/QR capture (PO). O1–O3 defaults above pending PO confirmation.

## 11. Task list (on approval)
1. **DB/migrations** — `referrals` table; `referral` config namespace (seed v1, dark); system
   account seed; `verification_method` enum `referral` + deed CHECK updates; `is_system` user flag.
2. **identity** — referral code model + `GET /me/referral` + `GET /referrals/preview`; optional
   `ref` on signup; `MemberReferred` event; guards.
3. **deeds** — `referrals` model + handlers (`MemberReferred`, `DeedVerified`,
   `DeedWithdrawn`/`DeedRejected`); referral credit-deed creation + reversal; `_referrals.py`;
   `deeds.service` reads; recursion guard.
4. **feed** — skip-if-referral guard in `sync_post`.
5. **fraud (optional)** — referral-concentration signal / cap enforcement.
6. **frontend** — "Invite a friend" entry (share link + QR, in-person framing); the referral
   Verified Deed renders in "My deeds" with its description; `/join?ref=` carries the code into
   signup.
7. **tests** — unit + integration: credit-on-first-independent-deed, once-per-invitee, self-referral
   blocked, independence rule, reversal on withdraw/reject, not-in-feed, counts toward
   count/points/prize-rank, shared-device withhold, architecture/boundary tests.
8. **docs/SEC** — `docs/M7A-SEC.md` security review before PO sign-off.
