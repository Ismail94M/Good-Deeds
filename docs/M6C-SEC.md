# M6C LinkedIn Sharing & Achievement Showcase: security review SEC6C (2026-11-29)

**Scope:** `git diff ee55de3..d66d5eb` on `m6c-linkedin` (d66d5eb "M6C build: C1 + C2"):
- the new `showcase` module (`_shares`, `_selection`, `_content`, `_page`, `_render`, `_fonts`, `_images`, `_limits`, `router`, `handlers`, `jobs`, `models`, `schemas`), the bundled fonts and their licences;
- `scoring/_showcase.py` (`shareable_awards`), `deeds.service.verified_deed_count`, `media.service.live_avatar_ref`/`live_avatar_image`;
- `registry.module_root_routers` and the root mount in `main.py`, migration 0035, the `linkedin` share target, the Dockerfile `libfribidi0` layer;
- the frontend (`features/showcase/*`, `ShareSheet`, `shareHelpers`, `ProfilePage`, `HeroTitles`, `vite.config.ts`).

It is a read-only review against `docs/M6C-DESIGN.md` (D126–D136, §7, §9, the decision log Q98–Q110) and CLAUDE.md.

**Checks run:**
- `tests/test_architecture.py` (26 passed).
- New reproductions in `backend/tests/showcase/test_sec.py` (24 tests: 16 passed, 8 `test_bug_*` fail on purpose, one per finding below that has a test).
- A renderer fuzz run over unusual Unicode (BASIC layout; Raqm isn't available in the Windows venv) with timings: preview about 0.08 s, `og` card about 0.11 s, `square` card about 0.14 s.

**Result:** no Critical or High findings. Two Medium, nine Low.
- **What is sound:**
  - Authorization, the frozen-and-re-checked selection (D127) and the revoke/render serialisation.
  - The neutral answers with no oracle, and the HTML escaping and CSP.
  - The avatar opt-in.
- **What the findings are about:**
  - the background jobs' behaviour when storage or rendering keeps failing;
  - the per-IP limit when the app runs behind a proxy;
  - data kept after the purge;
  - small audit and config-hardening gaps.

| ID | Severity | Summary |
|---|---|---|
| SEC6C-M1 | Medium | `showcase.hold_revoked` spins in a tight loop during a storage outage (it counts attempts, not holds), and every `GET /showcase/shares` runs a sitewide hold sweep |
| SEC6C-M2 | Medium | S6/S7 per-IP limits key on the proxy's address: behind Vite (or a production proxy without `--proxy-headers`) all visitors share one 120/min bucket, so one client can take every share page and preview down |
| SEC6C-L1 | Low | A share whose render fails every time stays at the head of `render_due` forever (no attempt cap or backoff), blocking every other render |
| SEC6C-L2 | Low | `purge_due` is starved the same way: 20 shares that never purge block the purge of all later ones |
| SEC6C-L3 | Low | `rendered_state` (name, city, area, handle, avatar ref, labels) is kept forever after revoke and purge, and after account deletion (Q107 "every derivative") |
| SEC6C-L4 | Low | Any suspension, even a temporary one, permanently switches off every share (triggered by any anonymous view), and the D135 audited support restore doesn't exist |
| SEC6C-L5 | Low | An admin revoking through S5 needs no reason: the audit row records the constant `"S5"`, while the admin endpoint requires a 5–500 character note |
| SEC6C-L6 | Low | `GET /admin/showcase/shares` (every share code of a member) isn't audited |
| SEC6C-L7 | Low | Shareability of titles is checked by `title_key` only, never by place: a config whose `hero` rule lists more than place 1 makes ranks shareable (Q102) |
| SEC6C-L8 | Low | Live card images are served `public, max-age=3600`: shared caches keep serving a card for up to an hour after a revoke (Q107 "at once") |
| SEC6C-L9 | Low | `post_text_hash` is an unsalted HMAC under the app-wide `secret_key`, with no stated use |

---

## Findings

### SEC6C-M1 (Medium): the hold job spins while storage is failing

- **Location:**
  - `backend/app/modules/showcase/jobs.py:118-128` (`hold_revoked`: `while True … if count < _images.BATCH: return`);
  - `backend/app/modules/showcase/_images.py:307-321` (`hold_pending` returns `len(ids)`, the number *attempted*);
  - `_images.py:296-301` (a failed move leaves `images_held_at` null, so the same rows are picked again);
  - `backend/app/modules/showcase/router.py:165-166` (`list_shares` calls `hold_pending`, a sweep of up to 20 *other members'* shares, inside a member's GET).
- **Description:** If 20 or more revoked shares are waiting for their move and storage is failing (an outage, expired keys, a full bucket), each `hold_pending` call returns 20, so the loop never ends. It re-selects the same 20 rows at once, with no sleep or backoff, issuing 20 failing `copy` calls and 40 row-lock transactions per turn until storage recovers. The `queueing_lock` stops duplicate jobs, but this one job keeps its worker slot on the `showcase` queue, where `render_pending` and `purge_revoked_images` also run. Separately, each `GET /api/showcase/shares` (120/min per member) adds 20 more storage attempts, so an outage gets worse as members open their *Shared pages*. Any member's list request also does storage work for others' shares.
- **Exploit / scenario:** SeaweedFS (or GCS later) goes down for 30 minutes while an admin bulk-revokes shares after an abuse report, or the hourly sweep switches off a batch of shares of a blocked ring. The worker spins until storage comes back, and renders of new shares stall. Reproduced in `test_bug_hold_job_stops_when_every_move_keeps_failing` (BATCH patched to 1: the job never returns).
- **Fix:**
  - Make `hold_pending` return the number *held* (successes), or stop the job after one batch with any failure.
  - Order by `revoked_at` but skip rows that failed recently: add `hold_attempts`/`hold_retry_at` with exponential backoff, or `FOR UPDATE SKIP LOCKED` plus `revoked_at` paging.
  - In `list_shares`, hold only the caller's own shares that this request switched off (as S5 and S6 do with `_hold`) and leave the rest to the job.

### SEC6C-M2 (Medium): S6/S7 rate limits are shared by every visitor behind a proxy

- **Location:**
  - `backend/app/modules/showcase/router.py:263` and `:300` (`limiter.hit(f"showcase:page:ip:{client_ip(request)}", config.rate_page_ip)`);
  - `backend/app/core/ratelimit.py:103-106` (`request.client.host`);
  - `frontend/vite.config.ts` (`'^/s/': { target, changeOrigin: true }`, no `xfwd`);
  - `backend/Dockerfile:24` and `docker-compose.yml:47` (uvicorn without `--proxy-headers`/`--forwarded-allow-ips`).
- **Description:** D128 serves `/s/*` through the web origin's proxy. Every S6/S7 request then arrives from the proxy's address: 127.0.0.1, or the `web` container. So `rate_page_ip` (120/60 s) is one global bucket for all visitors, for S6 and for S7 separately. Each page view costs one S6 hit and one S7 hit (the `<img>`). The comment in `ratelimit.py` describes the fix, but nothing configures it. Before M6C this mattered only for a few per-IP endpoints. `/s/` is the one surface built to be opened by strangers and by LinkedIn's crawler.
- **Exploit:** A single client sends 120 requests a minute to `/s/anything`. Every share page then answers 429 for everyone. LinkedIn's crawler, fetching a member's link at post time, receives 429 or no `og:image`, and keeps that broken preview (L2: "LinkedIn keeps its own cached copy"). With per-IP keys working, the same attacker needs many addresses.
- **Fix (before go-live, Q99):**
  - Run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy address>`, and have the proxy set `X-Forwarded-For` (`xfwd: true` in Vite for development; the production proxy in M6B).
  - Add a test that two different `X-Forwarded-For` values get separate buckets when the trusted proxy is configured.
  - Optionally exempt or separately limit known crawler user agents, so a flood can't break preview fetches.

### SEC6C-L1 (Low): a render that always fails blocks every other render

- **Location:** `backend/app/modules/showcase/_shares.py:652-656` (on any upload or render exception: commit, `return False`, and `render_requested_at` is unchanged); `_shares.py:666-684` (`render_due`: oldest `render_requested_at` first, `LIMIT batch`); `jobs.py:99-115` (5 per batch, up to 10 batches, the same rows each time).
- **Description:** A share that fails deterministically keeps the oldest `render_requested_at`, so it is selected first on every run, every 5 seconds, forever. Five such shares fill every batch of `RENDER_BATCH = 5`, so no other share is ever rendered. New shares then stay "rendering", and the composer tells members to wait before posting. No crashing input was found: the fuzz set in `test_renderer_survives_unusual_unicode` passes with BASIC layout. Raqm (production) wasn't testable on Windows, and a Pillow, font or storage regression would be enough to trigger this. The same applies to a share whose avatar bytes make `ImageOps.fit` raise (outside the `_avatar_image` try).
- **Reproduction:** `test_bug_one_failing_render_does_not_block_every_other_render`.
- **Fix:** Add `render_attempts` and `render_retry_at` with backoff, and give up after N attempts. A share that gives up can be switched off or flagged in logs; it already serves the neutral image. Select with `FOR UPDATE SKIP LOCKED` ordered by `render_retry_at`, not by the original request time. Wrap the whole `render_card` path in `render_one` so a renderer error is logged with the share id.

### SEC6C-L2 (Low): purge starvation

- **Location:** `backend/app/modules/showcase/_images.py:348-386` (the 20 oldest `images_held_at` with `images_purged_at IS NULL`; a failure or a surviving object only logs); `jobs.py:155-166` (stops when fewer than `BATCH` are purged).
- **Description:** If the 20 oldest held shares can never be purged, the daily job picks the same 20 every day and never reaches later shares. For example, an object the store refuses to delete (object lock, a permissions slip on `showcase/held/`), or a HEAD that keeps failing. Their images then stay beyond the 7 days the PO promised (Q107). Failure paths are retried, but only for the head of the queue.
- **Reproduction:** `test_bug_purge_is_not_starved_by_a_share_that_never_purges`.
- **Fix:** As for L1: add `purge_attempts`/`purge_retry_at`, or page past failed ids within a run (`id > last` or `images_held_at > last`). Alert, for example with a log at ERROR level, when a share is past retention + 1 day without `images_purged_at`.

### SEC6C-L3 (Low): the card's text outlives the purge and account deletion

- **Location:** `backend/app/modules/showcase/_shares.py:658` (`rendered_state = content.to_json()`: `name`, `city`, `area`, `handle`, `avatar_ref`, item labels including the region of a title); `_images.py:383` (the purge sets only `images_purged_at`); `handlers.py:46-48` (`UserAnonymised` only revokes); migration 0035 `:144-147` (`(card_version = 0) = (rendered_state IS NULL)` prevents clearing it).
- **Description:** Q107: "After 7 days: the originals and every derivative are permanently deleted". `rendered_state` is the exact text content of the card. It stays readable to the owner (`_stored_items` in S4) and to admins (`_admin_out`) forever. After account deletion it keeps the deleted person's display name, city, area and handle next to their `user_id`, which defeats the anonymisation (D8). Account deletion has no emitter yet (like SEC6-L5), so this is forward-looking.
- **Reproduction:** `test_bug_purge_scrubs_the_card_text_kept_in_rendered_state`.
- **Fix:** When the purge records `images_purged_at`, replace `rendered_state` with the item kinds only (for example `{"items": [{"kind": …, "label": GENERIC_LABELS[kind]}]}`, with no personal fields). On `UserAnonymised`, scrub at once, without waiting 7 days. Relax the check constraint to `card_version = 0 OR rendered_state IS NOT NULL OR images_purged_at IS NOT NULL`.

### SEC6C-L4 (Low): a temporary suspension destroys shares for good

- **Location:** `backend/app/modules/showcase/_selection.py:241-243` (`not is_active` → `RevokeReason.ACCOUNT_INACTIVE`); `_shares.py:553-555` and `:734-737` (the re-check in a *public* view revokes and holds); D135 ("Support restores go through an audited admin action only"): there is no restore endpoint or job.
- **Description:** The public page goes neutral for a suspended or blocked owner, which is correct. But the first anonymous visitor, or the hourly sweep, *permanently* revokes the share, and the images are purged 7 days later. When a suspension is lifted, or a block was a mistake, every link the member posted on LinkedIn stays dead, with no way back. The same holds for a deed or badge withdrawal that is later reversed on appeal. D127 asks for "no longer available", not for permanent revocation. The PO chose this for award withdrawal (Q107), but suspensions weren't discussed.
- **Reproduction:** `test_bug_a_lifted_suspension_does_not_destroy_shares_for_good`.
- **Fix (PO decision):**
  - Either treat an inactive account as a *transient* neutral state: S6/S7 neutral, no revoke, with `ACCOUNT_INACTIVE` used only for deletion.
  - Or build the D135 audited admin restore (allowed while `images_purged_at IS NULL`; moves `held/` back to `live/` and writes an audit row) and add it to the account-reinstatement runbook.

### SEC6C-L5 (Low): an admin S5 revoke records no reason

- **Location:** `backend/app/modules/showcase/router.py:177-188` (`note="S5"`); compare with `router.py:225-236` and `schemas.AdminRevokeIn` (`note`: 5–500 characters, required).
- **Description:** An admin can switch off any member's page through the member endpoint, without the justification the admin endpoint demands. The audit row says `reason = "S5"`. Audits elsewhere (M5 decisions, avatar removals) require a reason.
- **Reproduction:** `test_bug_admin_revoke_through_s5_needs_a_reason`.
- **Fix:** In S5, treat an admin like any member: 404 unless the share is theirs. Leave admin revokes to `/admin/showcase/shares/{id}/revoke`. The frontend has no admin UI on S5, so nothing depends on it.

### SEC6C-L6 (Low): the admin share listing isn't audited

- **Location:** `backend/app/modules/showcase/router.py:217-222` (`admin_list`: no `record_audit`).
- **Description:** §5 says "Admin: `GET /api/admin/showcase/shares?user=` and revoke (S5), audited". The listing returns every code, which is every public URL, plus the labels and view counts of a member's shares, live or not. A curious admin can browse any member's shares and open their pages, which also adds to the owner's view counts, without leaving a trace.
- **Reproduction:** `test_bug_admin_share_list_is_audited`.
- **Fix:** Write an audit row (`showcase_share.listed`, `entity_id` = the user id, actor) per call, and require a short reason query parameter, as for other look-ups of member data. Alternatively, record in the design that the listing is deliberately unaudited.

### SEC6C-L7 (Low): title shareability depends on the key, not the place

- **Location:** `backend/app/modules/showcase/_selection.py:92-96` (`t.title_key in keys`); `_limits.py:427-429` (`shareable_title_keys: ["hero"]`); migration 0020 `:120, :129-130` (`hero` = places [1] at ward and city level, `top3` = [2, 3]).
- **Description:** Today only first places carry the key `hero`, so City "Top 3" titles are correctly refused (`test_someone_elses_or_a_revoked_award_or_a_rank_title_is_refused`). But the `leaderboard` config is admin-editable. Publishing a level with `{"key": "hero", "places": [1, 2, 3]}`, or reusing `hero` for a new podium level, makes 2nd and 3rd places shareable as "Kindness Hero" without any code change. That breaks Q102 and makes the D136 explanation ("Awarded to the top member") false.
- **Reproduction:** `test_bug_a_hero_key_on_a_non_first_place_is_not_shareable`.
- **Fix:** Also require `t.place == 1` in `_shareable_titles` and in the live re-check (and in `ShareableTitle`; `place` is already on `HeroTitle`). Or validate in `LeaderboardConfig` that a key listed in `showcase.shareable_title_keys` has `places == [1]`.

### SEC6C-L8 (Low): live card images can be cached by shared caches for an hour after a revoke

- **Location:** `backend/app/modules/showcase/router.py:312-316` (`public, max-age={card_cache_seconds}`), config `card_cache_seconds: 3600` (migration 0035 `:54`).
- **Description:** The origin is correct: right after a revoke, S7 serves only the neutral image for every version (`test_revoke_moves_images_to_held_and_serves_only_neutral_content`). But `public, max-age=3600` lets any CDN, corporate proxy or browser cache keep serving the old card URL (`?v=N`) for up to an hour. Q107 asks that "the original card images are no longer publicly reachable" at once. LinkedIn's own copy is out of scope (we never promise to remove it), but our own caching tier is in scope.
- **Fix:** Use `public, max-age=300, s-maxage=60` (or `no-cache` with an `ETag` built from `share_id`/`card_version`/`revoked_at`, so revalidation is cheap). When a CDN is added in M6B, purge `/s/{code}*` on revoke and record that in the D135 runbook.

### SEC6C-L9 (Low): `post_text_hash` has no purpose and a shared key

- **Location:** `backend/app/modules/showcase/_shares.py:458` (`keyed_hash("showcase_post", body.post_text)`); `backend/app/core/security.py:83-89` (HMAC-SHA256 with `settings.secret_key`, no per-row salt).
- **Description:** The text itself isn't stored, which is good. But the hash is deterministic. Anyone holding `secret_key` (the same key that signs QR codes and OTP hashes) can confirm which shares used an unedited suggestion: there are three templates, and the link is known from `code`. They can also test guesses at edited text, and see that two shares carry the same text. Nothing reads the column. The design (§4) asks for a hash "not the text itself" without saying what it is for.
- **Fix:** Drop the column and the `post_text` field (data minimisation, DPDP). If it is needed later, for example to tell "used a suggestion" from "edited", store that one boolean instead, or HMAC with a per-row random salt under a separate key.

---

## Verified OK

**Authorization (S1–S5, admin)**
- S1–S3 need `OnboardedUser`; S4/S5 `CurrentUser`; admin endpoints `AdminUser` (moderators get 403).
- **`freeze`** (`_selection.py:158-199`) accepts only:
  - the caller's own unrevoked badges, from `shareable_awards(user_id)`;
  - unrevoked titles whose key is shareable;
  - a deed count of at least 1;
  - the caller's tier.
- **Refused** with `item_not_shareable` (`test_api.py:147`):
  - another member's badge or title id;
  - a revoked award;
  - a `top3` title.
- Duplicates are refused, and `extra="forbid"` rejects unknown fields.
- Titles exist only for finalised months: they are written only by `finalize_month`, under the `MonthFinalization` guard.
- S5 uses `_shares.owned`, which answers 404 for another member's share. S4 lists only `user_id = caller`.
- Admin revokes (both endpoints) write `showcase_share.revoked` audit rows with the owner id (see L5 and L6 for the gaps).

**Public page and image (S6/S7)**
- **No oracle:**
  - Unknown, revoked, kill-switched and auto-revoked codes produce `neutral_page(code)`, byte-identical apart from the echoed well-formed code. Malformed codes echo nothing.
  - The neutral PNG and its headers are identical for unknown, revoked and malformed codes (`test_unknown_revoked_and_malformed_card_images_are_identical`).
  - Both paths cost one indexed lookup.
  - Codes are `token_urlsafe(18)` (144 bits), unrelated to the handle, unique by constraint, and validated by `^[A-Za-z0-9_-]{16,64}$` before any query.
- **Old versions:** S7 serves bytes only when `v == card_version` *and* `rendered_state == live content` (`_shares.py:764`). Old, future, missing and zero versions get the neutral image, so a cached URL from before a re-render, a lowered count or a revoke never returns earlier content.
- **Held images** have no route. Keys use the internal share id, never the code, and the bucket is private.
- **No points, ranks, deed photos, places, other members or fraud state:**
  - `CardContent` holds only the name, tone, avatar ref, the opted-in city and area, the handle, and item labels.
  - `shareable_awards` returns labels, ids and tier order, never point values.
  - Held deeds count as scoring reports them (Q109), and holds are never mentioned.
  - Owner and award ids aren't on the page (`test_page_never_carries_ids_avatar_refs_or_the_owner_id`).
- **Avatar:**
  - It is drawn only when `show_avatar` (off by default, and refused unless `allow_avatar` is on and a live picture exists) *and* `allow_avatar` are set at render time.
  - `live_avatar_ref` returns None when the account isn't active, `avatars_enabled` is off, or the picture is taken down (`admin_removed`), moving or purged.
  - A change makes `rendered_state` differ, so S7 serves the neutral image until the re-render, and `render_one` re-reads the bytes and draws initials if the ref moved.
  - The picture leaves the server only inside the PNG: never a URL, and the ref is never in any response.
- **Suspended or blocked owner:** the page and the image (even at the current version) go neutral (`test_suspended_owner_gets_a_neutral_card_image_even_at_the_current_version`); see L4 for the permanence.

**HTML injection and headers**
- Every interpolated value in `_page.py` goes through `html.escape(quote=True)`: display name, place, labels, explanation terms and text, the handle in the href (which is also restricted to `[A-Za-z0-9_.]`), the code (validated), and the OG and Twitter attributes. `base_url` comes from settings.
- There are no scripts.
- The CSP is `default-src 'none'; img-src 'self'; style-src 'sha256-…'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`.
- Other headers: `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: strict-origin-when-cross-origin` (the code never leaves in a cross-origin Referer), `Cache-Control: no-store` on HTML, and `X-Robots-Tag` plus `<meta name="robots">` from config (`noindex`).
- A bidi override or newline in a display name can only affect the member's own preview text. This is the same as elsewhere in the app.

**Live re-check (D127) and races**
- **Never raised:** the count is `min(frozen, live)`, the tier is the lower of the two, and the badge and title values are frozen. A missing award causes `AWARD_WITHDRAWN`, checked on every view, before any handler runs (`test_live.py:179`).
- **Handlers:** `DeedWithdrawn`, `DeedRejected` and `DeedCountsForPointsChanged` re-check the doer.
- **Revoke vs render:**
  - `render_one` holds the share row `FOR UPDATE` across the re-check, the upload and the commit. `revoke` takes the same lock, so a render can't finish after a revoke, and a revoke after a render moves the *new* version.
  - A view racing a re-render reads a version that is deleted or moved, and gets the neutral image.
  - A count lowered between the render's re-check and its commit leaves `rendered_state` different from the live state, so S7 is neutral.

**Q107 lifecycle**
- S6/S7 are neutral from the moment `revoked_at` commits.
- S5, S6 and S4 hold the share they switched off right after commit; the job retries every 10 s (see M1).
- **The purge:**
  - It deletes every `held/` and `live/` key of all versions, plus anything listed under both prefixes.
  - It HEAD-checks every key and only then sets `images_purged_at`; a surviving object is retried (`test_public.py:215`).
  - Orphans from a failed partial render are caught by the listing.
- **Left in `showcase/live` after a revoke:** only the current version, which is moved, plus best-effort leftovers. Those have no route and are swept by the purge.

**Abuse and cost**
- **S2:** 60 per hour per onboarded account, items capped at `max_items` (12), and about 0.08 s of CPU per preview in a worker thread. This isn't a meaningful DoS lever.
- **S3:** 20 per day, 10 active (under an advisory lock), consent required.
- **Text width:** `_Pen.fit` is quadratic, but bounded by display name ≤ 60 and area ≤ 80 characters. Labels come from config (12 labels × 200 characters ≈ 1.2 s, admin-controlled only).
- **View counts:** shown only to the owner (`ShareOut`). They are not referenced by scoring, feed, fraud or notifications (grep). Inflation is harmless, and §9 "never a signal" holds.

**Renderer**
- **Avatar decoding:** avatar sources are our own 512 px WebP, read with a 2 MB cap. `_avatar_image` refuses anything over 4096² before decoding and catches every error, including Pillow's `DecompressionBombError` (`test_avatar_decompression_bomb_falls_back_to_initials`).
- **Unusual Unicode:** combining marks first, zalgo, RTL override, Arabic, emoji/ZWJ sequences, BOM and joiners, private-use and non-characters, astral planes, 60-character unbroken names and C0 controls all render both sizes without error (`test_renderer_survives_unusual_unicode`). Characters missing from the fonts draw as `.notdef` boxes, which is cosmetic.
- **Memory:** fixed canvases (at most 1080²) and LRU-bounded font caches.

**Frontend**
- **Links:**
  - "Copy text & open LinkedIn" uses `window.open(url, '_blank', 'noopener,noreferrer')` with `linkedin_share_url` from the server: `quote(url, safe="")` of the server-built `GD_WEB_BASE_URL/s/{code}`.
  - The deed sheet's LinkedIn link uses `encodeURIComponent` on the public deed URL.
  - The *Shared pages* "Open" link has `rel="noopener noreferrer"`.
- **No `dangerouslySetInnerHTML`.** The preview `<img>` gets the server's `data:image/png` string.
- **Clipboard:** written only on a user tap, with a failure toast.
- **`post_text`** is sent once, at create time, and only hashed (L9).
- **The `/s/` proxy** is a regex (`^/s/`), so `/settings` and `/scan/*` stay in the SPA, and no SPA route starts with `/s/`.

**Q40/Q86 regressions**
- `GET /api/public/deeds/{id}`, `/users/{handle}`, the scoring and social endpoints, and the deed share sheet text are unchanged by this diff. Deed previews stay generic, and avatars stay null on public endpoints.
- The only new public surface is `/s/`, and it carries the picture only inside the opted-in PNG (Q101).

**Dockerfile and fonts**
- `libfribidi0` comes from Debian with `--no-install-recommends` and cleaned lists. It is LGPL-2.1, loaded dynamically by Pillow's bundled Raqm, which is fine.
- `OFL-Inter.txt` and `OFL-NotoSans.txt` carry the copyright lines for Inter and all seven Noto scripts, plus the full OFL 1.1 text. `test_every_bundled_font_has_its_licence` checks this.
- `.ttf` is marked binary in `.gitattributes`.

---

## Notes (not security)

- D136 explains Kindness Hero as "the top member … in an area" using the ward minimums. City Kindness Hero titles (`hero` at city level) are also shareable, and the city level's minimums may differ, so the explanation can be inaccurate for them.
- A title's label names its region ("Kindness Hero · Koramangala · Oct 2026") even when "Your area" is unticked. The member sees the label before sharing, so this is disclosed, but the composer could say so.
- S6 answers 405 to `HEAD`. Some crawlers probe with HEAD first, so this is worth testing with LinkedIn's Post Inspector through a tunnel.

---

## Response (2026-11-29)

All findings are fixed on `m6c-linkedin` (not committed). Migration `0035` was edited in place, since it is unpushed and only on this branch. Both the test and dev DBs were downgraded to 0034 and upgraded again. The edit:
- drops `post_text_hash`;
- adds the backoff columns `render_attempts`/`render_retry_at`, `hold_attempts`/`hold_retry_at` and `purge_attempts`/`purge_retry_at`, with a non-negative check;
- adds the `render_failed` revoke reason;
- seeds config v1 with `card_cache_seconds: 300` and `render_max_attempts: 5`.

The reproductions in `tests/showcase/test_sec.py` are now passing regression tests with the same intent.

| ID | Fix | Tests |
|---|---|---|
| SEC6C-M1 | **Return value:** `_images.hold_pending` returns how many it **held**, not attempted, so `showcase.hold_revoked` stops at the first batch with failures.<br>**Backoff:** a failed move counts `hold_attempts` and sets `hold_retry_at` (30 s doubling, capped at 1 h, `_images.backoff`). The queue skips rows waiting out a backoff and goes fewest failures first.<br>**S4:** `GET /showcase/shares` does no storage work. A share its re-check switches off is held by the job. S5 and the admin revoke still hold their own share right after commit. | `test_sec.py::test_hold_job_stops_when_every_move_keeps_failing`; `test_public.py::test_hold_job_retries_a_failed_move` |
| SEC6C-M2 | **Setting:** new `GD_TRUSTED_PROXIES` (`app/core/config.py`, comma-separated addresses or CIDRs, default `127.0.0.1,::1`, validated at startup; updated 2026-11-30).<br>**Client IP:** `app.core.ratelimit.client_ip` reads `X-Forwarded-For` only when the direct peer is trusted. It walks right to left past trusted hops and takes the first untrusted address. A malformed chain falls back to the peer, or to one shared `unknown` limit when uvicorn has already replaced the peer. This fixes every per-IP limit at once (`rate_public_deed_ip`, photo reports, counts, `/s/*`).<br>**Proxy and uvicorn:** Vite sets `xfwd: true` on `/api` and `^/s/`. uvicorn runs with `--proxy-headers --forwarded-allow-ips "$GD_TRUSTED_PROXIES"`, both in `docker-compose.yml` (api, through `sh -c`) and in the backend `Dockerfile` `CMD`.<br>**Before launch:** the production proxy requirement is in the design's new "Before launch" note in §7. | `tests/test_client_ip.py` (17); `test_sec_followups.py::test_forwarded_visitors_get_separate_buckets_behind_a_trusted_proxy`, `::test_an_untrusted_peer_cannot_spoof_the_header` |
| SEC6C-L1 | **Backoff:** a failed render (avatar read, drawing or upload, now all in one `try` logged with the share id) counts `render_attempts` and sets `render_retry_at` with the same backoff.<br>**Give up:** after `render_max_attempts` (config, 5) the share is switched off with `render_failed`. That means a neutral page and the same hold/purge lifecycle.<br>**Queue order:** `render_due` skips rows in backoff and orders by attempts, then request time.<br>**Inactive owner:** a render for a suspended owner waits 1 h without counting a failure. | `test_sec.py::test_one_failing_render_does_not_block_every_other_render`; `test_live.py::test_sweep_and_renders_leave_an_inactive_account_alone` |
| SEC6C-L2 | `purge_due` uses the same per-share backoff (`purge_attempts`/`purge_retry_at`) and fewest-failures-first ordering, so a stuck share can't block later ones. A share past retention + 1 day without `images_purged_at` is logged at ERROR. | `test_sec.py::test_purge_is_not_starved_by_a_share_that_never_purges`; `test_public.py::test_purge_does_not_record_when_an_object_survives` |
| SEC6C-L3 | **Scrub:** `_images.scrub` replaces `rendered_state` with the item kinds and generic labels (`{"items": [{kind, label}], "scrubbed": true}`). Name, city, area, handle, the picture reference and real labels go; ids, timestamps and the reason stay.<br>**When it runs:** when the purge records `images_purged_at`, and at once for every share of the member, switched off or not, on `UserAnonymised` (`_shares.anonymise`). The existing `(card_version = 0) = (rendered_state IS NULL)` check still holds. | `test_sec.py::test_purge_scrubs_the_card_text_kept_in_rendered_state`; `test_sec_followups.py::test_account_deletion_scrubs_card_text_at_once` |
| SEC6C-L4 | **No view writes:** public views (S6, S7, HEAD) never change a share; the only write is the owner-only view count on S6 GET (Q106).<br>**Who switches off:** the handlers, the sweep (now every 10 minutes, since views no longer ask for re-renders) and the owner's S4 list.<br>**Suspended or blocked:** the re-check returns "inactive". Pages and images are neutral while it lasts, nothing is revoked, and the share is live again once the account is active.<br>**Deletion:** only account deletion switches shares off (`account_inactive`).<br>**Design:** D127 and §6 are updated. The D135 support restore is still not built (noted in D135). | `test_sec.py::test_a_lifted_suspension_does_not_destroy_shares`; `test_live.py::test_inactive_account_is_neutral_without_switching_off`, `::test_a_revoked_title_is_neutral_on_view_before_any_handler`, `::test_count_falling_to_zero_switches_a_count_only_share_off` |
| SEC6C-L5 | S5 is owner-only: anyone else, admins included, gets 404. Admins use `POST /admin/showcase/shares/{id}/revoke`, which requires a 5–500 character note. | `test_sec.py::test_admins_cannot_revoke_through_s5_without_a_note`; `test_api.py::test_s5_is_owner_only_even_for_admins` |
| SEC6C-L6 | `GET /admin/showcase/shares` writes `showcase_share.listed` (entity `user`, the member's id, actor = admin) on every call. | `test_sec.py::test_admin_share_list_is_audited` |
| SEC6C-L7 | A title is shareable only if its key is in `shareable_title_keys` **and** `place == 1`. This applies in S1, in `freeze` (S2/S3) and in the live re-check (a non-first place is dropped). `ShareableTitle` carries `place`. | `test_sec.py::test_a_hero_key_on_a_non_first_place_is_not_shareable` |
| SEC6C-L8 | Live cards are served `public, max-age=300` (`card_cache_seconds` default 300, validated at most 300), and the neutral image `public, max-age=60`. D129 is updated, with a note to purge `/s/{code}*` on revoke once a CDN exists (M6B). | `test_public.py::test_card_image_versions_and_neutral_image`; `test_config_and_db.py::test_bad_config_is_refused` |
| SEC6C-L9 | `post_text_hash` is dropped. S3 still accepts `post_text` (the frontend sends it), ignores it and stores nothing of it. This is documented in `schemas.ShareCreate`, `_shares.create` and design §4. | `test_api.py::test_create_stores_the_frozen_selection_and_an_unguessable_code` |

**Notes:**
- **(a) Kindness Hero wording:** City Kindness Hero titles are shareable (key `hero`, place 1), so the explanation now follows the levels of the titles on the card: "in an area", "in a city", or "in an area or city". Each level's configured minimums come from the new `ShareableAwards.hero_minimums`; with both levels it reads "(Area titles need at least 3 deeds …)", and City (minimums 0) has no parenthetical. Tests: `test_sec_followups.py::test_hero_explanation_follows_the_title_level`, `::test_page_explains_a_city_title_as_a_city`.
- **(b) Titles name their place:** title labels still name their area or city. Design §3.2 now says "titles include their place".
- **(c) HEAD:** `/s/{code}` and `/s/{code}/card.png` answer `HEAD` (same headers, never counted as a view). Test: `test_sec_followups.py::test_head_is_supported_and_never_counted`.

**Also:** `tests/fraud/test_qa_m5_access.py` lists the two showcase admin routes as `LATER_ADMIN` (from the build). Restart the API and worker after this change, and rebuild the image for the new `CMD` (`docker compose up -d --build api worker`).
