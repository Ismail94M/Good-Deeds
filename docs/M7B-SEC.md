# M7B — In-person Invitations: security review

Scope: the in-person QR invite flow added in M7B (docs/M7B-DESIGN.md) — the rotating
`invite_token`, the public `/invite/{token}` sign-up path, the confirm/decline state machine with
its optional recognition note, and the suspicious-invitation fraud detector. It builds on the M7A
referral review (docs/M7A-SEC.md); only the M7B surface is covered here.

Result: **0 high / 0 medium / 4 low.** The low findings are accepted or already mitigated, with
reasons below. A focused manual pentest against the running stack is in the last section.

## Design principles carried in

- **Nothing is awarded on a scan.** A scan only creates the account + an `awaiting_confirmation`
  referral (D-M7B-2). The referral credit (a Verified Deed for the inviter) is unlocked only after
  the inviter **confirms** *and* the newcomer completes their first independently-verified counted
  deed (reporter ≠ inviter) — the same M7A credit gate, now also gated on `CONFIRMED` (D-M7B-5).
- **The recognition note is not a good deed.** It is an optional, private label the inviter keeps;
  it creates no deed, verifies nothing, and earns no points (§6, D-M7B-5).
- **A detector only opens a case for admin review and changes nothing else** (M5 D-98).

## Invariants verified (no findings)

1. **Token integrity.** `invite_token` is an HMAC-signed `<short_id>.<window>.<signature>` (the M2
   rotating-QR scheme, `identity/_qr.py`, purpose `"invite-qr"`, distinct from the `"qr"` doer
   code). The signature is keyed per `key_version` (kill-switch) and bound to the 30 s window;
   `resolve_invite_token` recomputes it over the accepted windows (current + grace) and returns
   `None` on any mismatch, malformed shape, unknown short id, or decode error. A forged or edited
   token resolves to nothing.
2. **Single-use per window (D-M7B-1).** `_capture_invite` inserts `invite_consumptions`
   `(inviter_user_id, window)` with `ON CONFLICT DO NOTHING`; a second registration on the same
   token-window finds the row taken and captures no referral. A screenshot of the code is useless
   past its window (rotation) and useless a second time within it (consumption).
3. **No self-referral / no loop.** The invitee is always a brand-new account created in the same
   request, so it can never equal the inviter; the active-invitee partial unique
   (`uq_referrals_active_invitee`) still blocks a second active referral for the same newcomer.
4. **Confirm/decline are owner-only and safe.** Both load the referral `FOR UPDATE` and 404 (not
   403) when it isn't the caller's — a non-owner cannot tell a referral exists (deeds-module
   convention). Confirm is idempotent on an already-confirmed row and refuses a non-awaiting row
   (409); neither endpoint can move a referral out of a terminal state.
5. **Recognition input is bounded and inert.** `recognition_kind` is validated against the
   config allow-list and dropped to `NULL` otherwise; `recognition_note` is run through
   `_safe_text` (control/NUL stripped, trimmed, ≤ 500 chars). It is stored as data, rendered only
   back to the inviter, and React escapes it on display — no HTML/script path.
6. **No new PII in events or notifications.** `ReferralAwaitingConfirmation` carries only ids; the
   `INVITE_CONFIRM` notice names the invitee as the actor (the same public summary shown
   everywhere) and its text is rendered at read time, so a later anonymisation or withdrawal reads
   neutrally.
7. **Credit stays out of the feed, map and concentration.** Referral credit deeds are
   `verification_method = referral` with a system reporter and no location; `feed.sync_post` skips
   them, they have no area, and scoring exempts them from the pair dampener, the system-reporter
   award and concentration/tie-break — unchanged from M7A.
8. **Module boundaries.** The detector lives in `fraud`, which may import `deeds.service`; it reads
   `deeds.recent_qr_invite_count` and subscribes to the re-exported
   `deeds.ReferralAwaitingConfirmation`. `tests/test_architecture.py` passes.

## Low findings

- **L1 (accepted) — `GET /invite/{token}/preview` is public and only globally rate-limited.** It
  returns the inviter's public display name/handle so the newcomer sees who invited them before
  signing up. A valid token is required (unguessable HMAC), so this exposes nothing a resolved
  scan wouldn't; it is consistent with the public `/users/{handle}` and the M7A
  `/referrals/preview`. No per-token throttle added.
- **L2 (mitigated) — recognition note is attacker-controlled free text.** Only the inviter who
  wrote it ever sees it, it is sanitised by `_safe_text` and escaped by React, and it is never
  emailed or placed in a header. Residual risk is self-targeted only.
- **L3 (mitigated) — a live token could be relayed to a remote stranger inside its ~60 s window.**
  The window + grace is short and the token is single-use per window, so at most one remote
  registration per window is possible, and it still produces only an `awaiting_confirmation`
  referral the inviter must actively confirm — no credit, no automatic trust. Shrinking
  `window_seconds` is a config lever if abuse appears.
- **L4 (accepted) — the invite-anomaly detector is volume-based.** Verify-first sign-up opens no
  session and carries no device/IP, so the detector keys on invite *volume* per inviter
  (`qr_max_per_inviter` within `qr_window_hours`) rather than device sharing. A patient attacker
  spreading invites under the threshold would not trip it; this is defense-in-depth behind the
  hard guards (single-use tokens, confirmation gate, independent-reporter + shared-device credit
  gates, prize cap), and the threshold is a config lever. The case it opens changes nothing
  automatically (admin review only).

## Pentest (focused, 2026-12-03)

Run in-process against a real head-migrated DB (`gooddeeds_m7b`, revision 0045) via the ASGI test
client (`tests/identity/test_m7b_pentest.py`, 17 cases, green). A bare-`uvicorn` HTTP run was
tried first but is unreliable on Windows — uvicorn forces a `ProactorEventLoop`, which psycopg's
async mode can't use, so *every* DB call 500s regardless of input (the CLAUDE.md event-loop
gotcha, not an app bug). The in-process client uses the selector loop the app needs.

- **PT-M7B-1 (clean) — the PT-M7A-1 class does not reach M7B.** The public `GET /invite/{token}/preview`
  and the `invite_token` sign-up path were hit with: empty, whitespace, a bare NUL, a NUL *inside*
  the short id (`GD\x00….w.sig`), malformed shapes (`a.b.c`, `.....`), a 5 000-char token, a SQLi
  string (`'; DROP TABLE users;--`), path traversal (`../../etc/passwd`), a real display id
  (`GD-7K3M9Q0`), an emoji token, a well-formed token with a wrong/short signature, and a negative
  window. Every one resolves to `None` → the router returns **404**; sign-up with a bogus
  `invite_token` returns the neutral **202** and creates the account *unlinked*. None raised.
  The guard is structural: `_qr.parse_token` strips, length-caps (≤ 64) and `fullmatch`-es a strict
  ASCII regex, returning `None` before `_active_doer` ever issues a query — so, unlike M7A's
  `/referrals/preview` (which passed `ref` straight into a handle lookup and crashed on NUL,
  PT-M7A-1, since fixed), no hostile value reaches the database here.
- **PT-M7B-2 (accepted) — `/invite/{token}/preview` is public and only globally throttled.**
  Same as L1: a valid HMAC token is required, so it leaks nothing a completed scan wouldn't, and it
  matches the existing public `/users/{handle}` and `/referrals/preview`.
- **Confirm/decline, replay and recognition input** are covered by the automated abuse tests
  (`tests/deeds/test_m7b_confirm.py`, `tests/identity/test_invite_qr.py`): owner-only 404,
  idempotent confirm, non-awaiting 409, single-use `invite_consumptions` on replay, and
  `recognition_kind`/`recognition_note` validation + sanitisation. All green in the gate.

## Notes

- Config: new `invite_qr` namespace (`enabled`, `window_seconds = 30`, `grace_windows = 1`), seeded
  by migration 0043; `referral.confirm_expiry_days` + `referral.recognition_kinds` added by 0042;
  `fraud.invite_anomaly` thresholds + enable by 0045.
- Expiry: `deeds.expire_referrals` (every 15 min) flips `awaiting_confirmation` past
  `confirm_expiry_days` to `expired`, so an unconfirmed invite cannot linger as a pending credit.
