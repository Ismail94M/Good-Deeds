# M6D — Geographic Intelligence & Visualization: security review

**Scope:** the M6d geographic surface — the `geo` module (`/api/geo/areas`, `/aggregates`,
`/points`, `/stats`), the area-vs-area rankings (`/api/leaderboards/areas`), their supporting
reads in `deeds` and `scoring`, and the frontend map (`features/geo`). Reviewed against the code
on branch `m6d-geo-design` (through commit `87a33cb`).

**Method:** threat-modelled against the design's two invariants (docs/M6D-DESIGN.md §8) —
**(i)** no deed's true location is returned or reconstructable, and **(ii)** no contributor
identity is returned or reachable from the geographic surface — then read the implementation and
the test suite for each.

**Verdict: 0 high, 0 medium, 7 low.** The core anonymity and no-coordinate invariants are
enforced in code and pinned by executable tests. The low findings are residual hardening items
and operational notes; none breaks an invariant.

---

## Invariants verified (no findings)

- **No true coordinate leaves the server.** `deeds.location` is never selected into any response.
  Scatter dots are produced by `ST_GeneratePoints(ward_boundary, 1, seed(deed_id))` — a point
  inside the deed's ward derived from the **deed id alone**, with the real coordinate never an
  input (`deeds.service.anonymized_points`). It is therefore deterministic/stable across requests
  and not invertible. Pinned by `tests/geo/test_points.py` (in-ward, not-the-true-location,
  stable-across-requests). No `ST_AsGeoJSON`/`ST_AsText` is applied to a deed point anywhere.
- **No contributor identity on the geographic surface.** The `geo` reads join no user-identity
  table; `/geo/*` responses carry no user id, handle, display name or avatar, and no `deed_id`.
  The scatter's impact band is computed by looking the deed id up against `scoring.deed_impacts`
  **inside** the composition and then dropping it before the response (`geo/_reads.points`).
  Pinned by the "no-identity leak" assertions across `tests/geo/*` and the ranking tests.
- **Visibility gate.** The map's scatter/aggregates/stats count only `feed.listed_deed_ids`
  (published post, hidden by neither party), which excludes withdrawn, rejected, removed, held and
  party-hidden deeds, and self-logs (a separate, never-exposed table). Pinned by
  `test_aggregates::test_hidden_deeds_are_excluded`.
- **Rankings integrity.** Area rankings aggregate `points_ledger` rows with `counts_for_prize_rank`
  (which already drops held/rejected deeds and reporter rows) and net awards minus reversals per
  deed, so withdrawals/holds are reflected. Aggregate only — no identities. Scoring never imports
  feed (enforced by `tests/test_architecture.py`).
- **Authorization & rate limits.** Every geo and ranking endpoint requires a signed-in user
  (`CurrentUser`, Q10) and is limited per account **and** per IP from config
  (`geo.rate_read_user`/`rate_read_ip`, `scoring.rate_me_user`/`rate_public_ip`). Pinned by the
  `require_sign_in` tests.
- **Input validation.** `period`, `category` and ranking `level` are validated server-side (400 on
  a bad value); filters are enum/number only (no raw SQL from params). Pinned by the
  bad-params tests.
- **Minimum-sample thresholds.** Individual scatter dots appear only for a ward with
  ≥ `min_ward_points` eligible deeds, with a per-doer-per-ward cap; areas are ranked only with
  ≥ `min_deeds` and ≥ `min_contributors`. Pinned by the threshold/cap tests.

---

## Low findings

**SEC6D-L1 — Ward aggregate counts are not minimum-suppressed.**
`/geo/aggregates` returns a count per ward with no lower threshold, so a ward with a single deed
shows `deed_count: 1`. The ward is already the public granularity (its `area_name` is shown on the
public deed page) and the count carries no identity, so this is not an identity leak, but a
1-deed ward is a weak inference vector when combined with outside knowledge. *Recommendation:* the
`geo.min_cell_count` config value exists; apply it to ward aggregates too (suppress or band
sub-threshold wards) when grid binning is added. Accepted for v1.

**SEC6D-L2 — Area-ranking impact sum with few contributors.**
`AreaRankingRow.impact` is the area's net doer points. The `min_contributors` threshold (seeded 2)
keeps it over ≥ 2 people, but at exactly 2 a contributor who knows their own points could infer
the other's. *Recommendation:* raise the production `min_contributors` to 3, or band/drop the raw
impact sum in the row. Low: the threshold already blocks single-person disclosure.

**SEC6D-L3 — Impact bands are relative to the result set.**
Scatter impact bands are quantiles of the current filtered result, so a deed's band shifts with
the filter. This is intentional (coarse, relative, never an absolute point total, D69) and leaks
no personal points; noted so it is not mistaken for a stable per-deed score.

**SEC6D-L4 — `bbox`/zoom not yet implemented.**
The map serves city-wide points capped by `max_points`; the design's `bbox` narrowing is not wired
yet. When added, it must clamp to `geo.bbox_min_span_degrees` (already in config) and grid-snap, so
a client cannot narrow the viewport to triangulate. Tracked for the grid-binning slice.

**SEC6D-L5 — Third-party basemap tiles.**
The frontend fetches basemap tiles from `tiles.openfreemap.org`. Only tile coordinates leave the
browser (no user or deed data), but it is a third-party dependency and a privacy/availability
consideration. *Recommendation:* for production, self-host Protomaps PMTiles (the approved Q2
fallback) so no map traffic leaves the platform.

**SEC6D-L6 — Anonymity depends on config thresholds.**
`min_ward_points`, `per_doer_ward_cap`, `min_contributors` and `sensitive_categories` are runtime
config. A careless publish (e.g. `min_ward_points: 1`) would weaken scatter anonymity.
*Recommendation:* add floor validators to `GeoConfig`/`AreaRankingConfig` (e.g. `min_ward_points`
and `min_contributors` ≥ 2) so an unsafe value cannot be published.

**SEC6D-L7 — Beneficiary band is self-reported.**
The scatter's beneficiary band comes from `deeds.beneficiaries_count`, which is self-reported and
unvalidated. It is coarse-bucketed and carries no identity; noted so it is read as self-reported,
not measured, reach.

---

## Notes
- No device/IP/phone hashes, and no personal points, are read or exposed by M6d (D95/D106/D69
  unchanged).
- A full-build QA pass and the executable anonymity invariants live in `tests/geo/` and
  `tests/scoring/test_area_rank.py`.
