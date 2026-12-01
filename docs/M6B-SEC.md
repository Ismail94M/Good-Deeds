# M6B Cloud Email: security review SEC (2026-12-01)

**Scope:** the `m6-cloud` branch off `origin/main` 3ec74a1 (design `docs/M6B-DESIGN.md`, D137–D151; migration 0036; commits 942ce1a design, 7dac2d3 DB+config, 6cbd08a `core/email.py`, 66d55ed delivery/verification/unsubscribe/SNS webhook/templates, e56b031 tests, fb9516c frontend). New: `core/email.py`; `notifications/_email.py` and `notifications/_sns.py`; the `notifications.send_email` job; `identity` email verification (`issue/verify/request`, endpoints, `EmailVerificationRequested`); email tables (`notification_deliveries`, `email_suppressions`, `notification_email_preferences`, `notification_daily_email_counts`, `email_verifications`); per-category email preferences and one-click unsubscribe; the frontend Email section, verify page and banner. Read-only review against `docs/M6B-DESIGN.md`, `docs/M5-DESIGN.md` D101, and CLAUDE.md. Checks: `ruff` + `mypy` clean; `tests/notifications/test_email.py` + `tests/identity/test_email_verification.py` (29) and the identity+notifications suites (399) green; frontend 158 green.

**Result:** no Critical or High findings. **0 Medium, 6 Low.** The core controls are sound: email bodies carry no member data or review detail (rendered from static templates, D101/D150); the delivery log stores no address/subject/body; the SNS webhook gates on the topic ARN, verifies the Amazon signature, and host-allowlists every outbound fetch (SSRF); header values reject CR/LF/NUL (no header injection — the PT-002 class); verification tokens are single-use, hashed, expiring and superseding; and SES SMTP credentials are env-only and refused in production when unsafe. The Low items are about dropped mail under caps, a cross-address suppression edge, stateless-token lifetime, and a status oracle.

| ID | Severity | Summary |
|---|---|---|
| SEC-B-L1 | Low | A non-transactional email dropped by the per-recipient daily cap is `skipped`, not deferred — it is lost, not sent the next day |
| SEC-B-L2 | Low | Hard-failure suppression counts failures per `user_id`, so a user who corrects their address could suppress the new address from old failures |
| SEC-B-L3 | Low | The one-click unsubscribe token never expires and is not revocable (idempotent, off-only, but a leaked List-Unsubscribe URL keeps working) |
| SEC-B-L4 | Low | The verification email mints a fresh token per send attempt; a transient-retry could invalidate a token from an earlier attempt still in the inbox |
| SEC-B-L5 | Low | The SNS webhook body echoes a short status word (`suppressed_1`, `bad_signature`); a mild internal-behaviour oracle for anyone who reaches the endpoint |
| SEC-B-L6 | Low | `email_verifications` and `email_suppressions` are not under the append-only trigger; a DB-level actor could edit/delete suppression or verification rows |

---

## Findings

### SEC-B-L1 (Low): daily-capped email is dropped, not deferred
- **Location:** `notifications/_email.py` `process` → `_take_daily_email_slot` returns False → `_skip(delivery, "daily_cap")`.
- **Description:** D146 caps per-recipient emails a day. Over the cap the delivery is marked `skipped`, so that notification never emails (the in-app row remains). This is acceptable for a nudge channel, but a burst day silently loses recognition/review emails rather than sending them the next day.
- **Fix (optional):** for over-cap non-transactional mail, leave `status=pending` with `next_attempt_at` set to the next IST midnight instead of skipping; or raise the cap. Keep account-safety exempt (already is).

### SEC-B-L2 (Low): suppression streak keyed by user, applied to address
- **Location:** `notifications/_email.py` `_maybe_suppress` counts `FAILED` deliveries for the `user_id` in the last 7 days, then suppresses the *current* address.
- **Description:** If a user's address was bouncing, they fix it (new address), and a new send still fails once for an unrelated reason, the accumulated failures for that user could suppress the corrected address. Low likelihood (threshold + 7-day window), and the primary suppression path is the SNS webhook keyed to the real bouncing address.
- **Fix (optional):** count failures per address hash rather than per user, or reset the streak on an address change / a successful send.

### SEC-B-L3 (Low): unsubscribe token is immortal
- **Location:** `notifications/_email.py` `make_unsub_token` / `parse_unsub_token` (signed `user:category:sig`, no expiry).
- **Description:** The token is stateless and never expires. It only ever turns a category **off** and is scoped to one user+category, so a replay just re-unsubscribes (idempotent, no escalation, no data read). But a List-Unsubscribe URL leaked from an inbox or a proxy log keeps working forever, and there is no way to revoke it.
- **Fix (optional):** include a coarse issued-at and reject very old tokens, or bind to `users.token_version`. Low priority given the off-only, per-category scope.

### SEC-B-L4 (Low): verification token minted per send attempt
- **Location:** `notifications/_email.py` `render_email` calls `identity.issue_email_verification` at send time; `issue_email_verification` deletes the user's unconsumed tokens (newest supersedes).
- **Description:** A transient send failure retries and mints a new token, invalidating any earlier one. Because a failed send means the earlier email did not arrive, there is normally no valid older token in the user's inbox, so the user-visible risk is negligible. Worth noting because "newest supersedes" + "mint on every attempt" together mean only the latest email's link ever works.
- **Fix (optional):** mint once and reuse within the TTL for the same pending delivery; not required.

### SEC-B-L5 (Low): webhook status echo
- **Location:** `notifications/router.py` `ses_sns_webhook` returns the `_sns.handle_message` status word (`ignored_topic`, `bad_signature`, `suppressed_N`, …) in the 200 body.
- **Description:** The endpoint always answers 2xx (so SNS doesn't retry), but the body reveals internal handling. It's rate-limited per IP and reveals no member data, but it is an avoidable behaviour oracle.
- **Fix (optional):** return an empty 200 body; keep the status word in server logs only.

### SEC-B-L6 (Low): email tables not append-only
- **Location:** migration 0036; `email_verifications`, `email_suppressions` (and the delivery/count tables) have no `forbid_modification()` trigger.
- **Description:** Unlike `audit_log`/`config_versions`, these are mutable by design (tokens consume, deliveries retry, counts increment, purge deletes). A DB-level actor could therefore delete a suppression (re-enabling mail to a complained address) or a verification row. This is a defence-in-depth note, not an app-path bug — the app never exposes such writes.
- **Fix (optional):** none needed for app safety; if desired, make `email_suppressions` insert-only with a separate released-at column rather than deletes.

---

## Controls confirmed (no finding)
- **No leakage (D101/D150):** every template is static copy with no names, deed details, review kinds, case data, coordinates or free text; the delivery log stores only `user_id`, kind, category, status and timestamps — never the address, subject or body. A verification link is the only dynamic value and is the recipient's own token.
- **Header injection:** `OutgoingEmail.__post_init__` rejects CR/LF/NUL in the recipient, subject and every header value — the same input-hygiene class as pentest PT-002.
- **SNS webhook:** acts only when `TopicArn` equals `GD_SES_SNS_TOPIC_ARN` (disabled when unset), then verifies the Amazon signature; the signing-cert and subscribe URLs must be `https://sns.<region>.amazonaws.com` (SSRF allowlist); nothing is written before the signature passes; bad input never raises.
- **Verification tokens:** single-use, keyed-hash at rest, 24 h TTL, newest supersedes; constant-time compare path; endpoints rate-limited per IP and per user; gate only non-transactional mail, never a product action (D144).
- **Suppression honoured** before every send, including account-safety mail.
- **Secrets:** `GD_SMTP_*` / `GD_EMAIL_*` are env-only, never logged, and production refuses the console provider or missing SMTP creds (mirrors SMS/storage).
- **Provider isolation:** SMTP talks only to the configured host; recipients always come from our own `users` row — no open relay, no user-controlled destination.
