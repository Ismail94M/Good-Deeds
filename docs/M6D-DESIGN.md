# M6d — Geographic Intelligence & Visualization (design / implementation plan)

**Status: PROPOSAL — not approved, nothing implemented.** Branch `m6d-geo-design` off `main` (`ff88a5f`). This document is the deliverable requested in the M6d brief §9: a complete architecture + implementation audit and plan, to be reviewed and approved before any feature code is written. `main` is untouched; no migrations, no feature code, no merges.

> **Note on the brief's final line.** The brief says, emphatically and repeatedly (§9, §10), *"Do not start coding immediately,"* *"Wait for my approval before implementing,"* *"Do not implement before approval,"* and *"Do not modify main or merge anything,"* and then closes with *"create a new branch and start implementation."* Those instructions conflict. This plan honours the dominant, repeated gate: the branch is created and the audit/plan delivered; **implementation is held for PO approval.** If you want code to start before sign-off, say so and I'll switch.

> **Revision — anonymity clarification (PO 2026-12-02).** The geographic layer visualises **anonymous good-deed activity only: a dot is a verified deed, never a user.** This applies to scatter, clusters, heatmaps, area rankings and *every* geo API. Specifically: no contributor id/name/handle/avatar/profile link ever appears in or is reachable from the geographic surface; clicking a dot shows only anonymous deed info (category, approximate location, verification date, impact, beneficiary info only when safe); original coordinates are never exposed and **display coordinates must not be reconstructable into the original**; no map interaction or API manipulation may retrieve a contributor's identity. **This supersedes the original brief's §2 "link to the corresponding public deed details"** — that page reveals the doer/reporter, so the deep-link is removed and anonymous detail is served inline. Sections 7, 8 and Q5 below are written to this rule.

Audit method: five parallel read-only sweeps of the codebase at `ff88a5f` (geo/PostGIS, leaderboard/ranking, deed verification/visibility/scoring, cross-cutting API/auth/privacy/jobs, frontend + map libraries). Findings below are grounded in those, with file references.

---

## 0. Scope

### In scope (the brief)
1. Interactive **map**: verified-deed geography, clustering, heatmap, cluster bubbles, zoom, dynamic cluster recalculation, area/city exploration.
2. **Scatter / location-point** layer at privacy-safe precision; each point → category, verification date, impact, beneficiary count (where safe). **Anonymous: a dot is a deed, never a person; no contributor identity and no link to the identity-revealing public deed page** (see Revision 2026-12-02).
3. **Geographic hierarchy**: Area → City → State → Country drill-down (reusing the existing `regions` hierarchy).
4. **Filters**: 7/30/90/365-day, category, impact score, area, city — all driving map + clusters + heatmap + stats together.
5. **Statistics**: totals, active areas, most-active areas, category distribution, change over time, highest-impact areas.
6. **Privacy/security** (critical): verified-only, never expose home/exact/sensitive locations, approximate coords + aggregation, minimum thresholds, no private/self-logged deeds, no coordinate retrieval via API manipulation, authz + rate limits.
7. **Area-wise rankings** (§10): rank areas/cities/states by a *fair* composite methodology (not raw counts), with periods, rank-change, and map↔leaderboard integration.

### Out of scope / explicitly preserved
- No change to M0–M6B behaviour, scoring rules, fraud, feed semantics, or existing leaderboards. Reuse, don't fork.
- No new scoring that conflicts with the existing impact-scoring ledger.
- No rewards/prizes tied to map or area-rank position (brief §10 product principle).
- State/Country **polygons** are out of scope unless a boundary dataset is added later (see Decision Q4); state/country *rankings* can still roll up by name via the closure table.

---

## 1. Existing geographic data & PostGIS capabilities

**Verdict: a strong spatial foundation already exists; the gap is exposure, not storage.**

| Capability | Status | Where |
|---|---|---|
| PostGIS extension | ✅ EXISTS | migration `0001_foundation` (`CREATE EXTENSION postgis`) |
| Deed location as PostGIS point | ✅ EXISTS | `deeds.location` `geography(POINT,4326)`, nullable, GiST-indexed (`ix_deeds_location`); `qr_scans.location` NOT NULL |
| Ward polygons | ✅ EXISTS | `areas.boundary` `geography(MULTIPOLYGON,4326)`, GiST `ix_areas_boundary`; 369 GBA wards seeded from `deeds/data/bangalore_areas.geojson` |
| Region hierarchy ward→city→state→country | ✅ EXISTS | `regions` + `region_closure` (migration `0019`), codes `IN` → `IN-KA` → `IN-KA-BLR` → ward; only `name` ever shown |
| Deed→area association | ✅ EXISTS | `deeds.area_id` FK, resolved once at create time by point-in-polygon (`_areas.resolve_area_id`: `ST_Covers`, else `ST_DWithin` 1500 m, else NULL="Bangalore") |
| Region roll-up (count once per level) | ✅ EXISTS | `deeds.service.region_ancestor_map(kind)` (D66) |
| City/State/Country polygons or centroids | ❌ MISSING | `regions` rows are name-only — no geometry, no representative point |
| Any API returning coordinates | ❌ MISSING | no endpoint returns lat/lng; only `has_location: bool` + coarse `area_name`. No `ST_AsGeoJSON`/`ST_AsText` anywhere in `app/` |
| Coordinate privacy transform (round/snap/jitter/geohash) | ❌ MISSING | coordinates stored at full float precision; privacy is by **non-exposure**, not transformation |
| `self_logs.location` spatial index | ❌ MISSING | minor; self-logs are never exposed anyway |

**The central fact:** the deeds module's entire privacy posture is *"coordinates never leave this module."* `deeds.location` is documented "never returned by the API"; area resolution runs only in-DB and never calls an external geocoder; on error it logs only the exception *type* so coordinate params can't leak. **M6d introduces the first coordinate-bearing surface the product has ever had.** That makes privacy engineering (§8) the gating design problem, not an add-on.

---

## 2. Existing location precision & privacy protections

- **Input:** lat/lng range-validated (−90..90, −180..180) then stored verbatim via `point_ewkt` — full precision, no truncation.
- **At rest:** full precision `geography(Point,4326)`.
- **On egress:** nothing. Public deed view (`feed.PublicDeed`) exposes `category, area_name, occurred_at, description, photos, like/comment counts` — **no coordinates, no beneficiaries, no exact place.** Signed-in detail adds `beneficiaries_count` + verification, still no coordinates.
- **Internal coordinate use** (`_common.lat_lng`, `ST_Y/ST_X`) stays inside `deeds` for plausibility/same-act grouping; comment: *"coordinates are never returned by the API."*
- **Existing k-anonymity-like precedent:** `scoring` gates **titles** (not board placement) behind `min_counted_deeds` + `min_distinct_reporters` (ward = 3 deeds / 2 reporters). This is the closest existing "minimum distinct count before an aggregate is treated as real" convention — M6d should extend the same idea to geographic cells (§6, §8).

**Implication:** M6d must *add* the privacy transforms that don't exist today. The real `deeds.location` must continue to never leave the DB; the map API returns only (a) **aggregates** per area/cell, or (b) **privacy-displaced** display points computed inside `deeds` — never the true coordinate.

---

## 3. Frontend mapping technology recommendation

**Current stack** (`frontend/package.json`): React `19.3.1`, Vite `8.3.6`, TanStack Query `5.107.1` (no Redux/RTK), Tailwind v4 (CSS-first), react-router v7 data router. **No map or charting library is installed.** Canonical feature pattern = `features/scoring/` (`scoringApi.ts` + `scoringQueries.ts` + pages/components + co-located `*.test.tsx`; shared `lib/api.ts`; tests use a `fetch`-spy `mockApi`, no MSW).

**Options evaluated** (open-source, no recurring API cost — brief §7):

| Library | Clustering | Heatmap | Scatter | Polygons | Notes |
|---|---|---|---|---|---|
| **MapLibre GL JS** (`react-map-gl` maplibre mode) | native (GeoJSON source `cluster`) | native `heatmap` layer | native `circle` layer | native `fill` layer | WebGL/vector; **all four asks native, no plugins**; free tiles via OpenFreeMap or self-hosted Protomaps PMTiles; heavier bundle, style-spec learning curve |
| **Leaflet** (`react-leaflet` + plugins) | `Leaflet.markercluster` | `Leaflet.heat` | circle markers | GeoJSON layer | smallest/simplest; raster tiles (free OSM); plugin-based; sluggish above ~10k points |
| **deck.gl** (over a MapLibre basemap) | aggregation layers | `HeatmapLayer`/`HexagonLayer` | `ScatterplotLayer` | layers | GPU, best for very large data; heaviest/most complex; overkill for Bangalore ward scale |
| **d3-geo / SVG choropleth** | manual | manual | manual | native SVG | no tiles/basemap, no API cost; fits "ward polygons, no coord leak" posture; but no pan/zoom basemap and you build interactions yourself |

**Recommendation: MapLibre GL JS via `react-map-gl` (MapLibre mode), with a free tile source.** It is the only option that covers clustering + heatmap + scatter + ward-polygon fills **natively with no plugins and no API billing**, scales to Bangalore-wide point volumes on the GPU, and wraps cleanly into the existing `features/<name>/` + TanStack Query pattern. Tiles: start with **OpenFreeMap** (free public vector tiles) and keep a self-hosted **Protomaps PMTiles** basemap as the no-dependency fallback (a single static file, zero recurring cost, aligns with the project's "avoid external data egress" posture). → **PO Decision Q1 (library)** and **Q2 (tile source / self-host)**.

A deliberately lighter alternative — **d3-geo SVG choropleth of ward polygons only** (no basemap tiles at all) — is the most privacy-conservative and dependency-free option and is worth considering if you'd rather not take a WebGL map dependency for v1. Called out as Q1 option C.

---

## 4. Backend API design

### 4.1 Module placement (important architectural decision)
The module-boundary rule (enforced by `tests/test_architecture.py`) says a module imports only `app.core` and another module's `service.py`, and — critically — **`scoring`/`leaderboard`-named files may never import `feed`**. This splits M6d cleanly:

- **Map + scatter + heatmap of *publicly visible* deeds** needs the **feed** visibility gate (`FeedPost.listed` AND live `Deed.status==VERIFIED`) and the **deeds** geometry. It must NOT live in scoring.
- **Area-wise rankings** aggregate the **scoring** `points_ledger` (existing impact, `counts_for_prize_rank`, `region_id`) and must NOT import feed.

**Proposed:** a **new `geo` module** that owns the map/stats endpoints and composes `deeds.service` + `feed.service` (both allowed). Area rankings are added as **new reads inside `scoring`** (ledger-based, no feed). The privacy-preserving coordinate transform is added as a **new `deeds.service` read** (so coordinates still never leave `deeds`). New cross-module names get added to the `test_architecture.py` allow-lists. → **PO Decision Q3 (new `geo` module vs. extend `feed`)**.

**Identity separation (2026-12-02):** the geo reads are deliberately **identity-free** — the `geo` module's point/aggregate/stats paths never select or join user-identity columns and never call an identity-bearing service, keeping contributor identity in a completely separate code path from the geographic surface. An architecture-level test will pin that the `geo` reads expose no user id/handle/avatar. Area rankings read only aggregate ledger sums per region (counts, not people).

### 4.2 New endpoints (all require a signed-in user, matching leaderboards; rate-limited per-user + per-IP with config-sourced specs)

Map/stats (`geo` module, mounted under `/api`):
- `GET /api/geo/areas` — ward GeoJSON (boundaries + centroids) for the current city, plus per-area aggregate counts for the active filter set. Geometry is public-granularity (ward) and safe.
- `GET /api/geo/aggregates?level=&bbox=&zoom=&period=&category=&min_impact=&region=` — server-binned cells (ward-level, or grid cells at higher zoom) with `{cell_id, centroid, deed_count, doer_count, category_breakdown}`; cells below the minimum threshold are suppressed (§8). Drives clusters + heatmap.
- `GET /api/geo/points?bbox=&period=&category=&region=` — **anonymous** scatter points for **listed + verified** deeds only. Each item carries the full anonymous card inline so no second call is ever needed: `{display_point, category, category_label, verified_date, impact_band, beneficiaries_band?, approx_area_name}`. **No `deed_id`, no contributor id/handle/name/avatar, and nothing that resolves to `/d/:id` or any identity-bearing endpoint** (so a client can never pivot a dot to a person). Returns nothing finer than the configured displacement; suppressed below the per-ward threshold.
- `GET /api/geo/stats?period=&category=&region=` — totals, active-area count, most-active areas, category distribution, change-over-time, highest-impact areas.

Area rankings (`scoring` module):
- `GET /api/leaderboards/areas?parent=&level=&period=&category=` — ranked child regions under `parent` (e.g. areas within Bengaluru), with the composite score (§7/§10), counts, unique contributors, beneficiary band, and rank-change vs. the previous equal-length period.

### 4.3 Reuse (no duplication)
- Hierarchy + roll-up: `regions`, `region_closure`, `region_ancestor_map`, `deed_region`, `default_region`.
- Visibility: `feed.service` `access`/`public` (`listed` + live verified). Reversals/holds reflected immediately via the feed's live-status recheck.
- Impact: `scoring` `points_ledger` (doer rows, `counts_for_prize_rank`, `region_id`, `period_month`).
- Auth/limits/config/jobs/events: exactly the existing patterns (`CurrentUser`, `Limiter` + `_limit`, `RuntimeConfig` namespace, Procrastinate periodic jobs with `queueing_lock`, domain events).

---

## 5. Database changes (minimise — brief §9)

Goal: avoid needless migrations. Two tiers.

**Tier A — likely required (small):**
1. **`geo` runtime-config namespace** (new `config_versions` rows via one migration): displacement radius, min-cell/min-ward thresholds, sensitive-category list + handling, zoom→grid-cell-size table, aggregate refresh interval, rate-limit specs, enabled periods. No schema change — just a seeded config namespace (same mechanism as `0022`/`0025`).
2. **Area-ranking config** added to the `leaderboard` (or `geo`) namespace: composite weights, period list (7/30/90/365/all-time), min-sample thresholds.

**Tier B — performance, add only if measured necessary (§9):**
3. **`geo_area_period_stats`** materialized aggregate table: `(area_id, period_kind, period_start, category)` → `deed_count, doer_count, impact_sum, beneficiaries_sum, active_days`, refreshed by a periodic job. This is the one genuinely new table proposed, and only if live aggregation on `deeds`/`points_ledger` with the existing GiST + board indexes proves too slow for the rolling-window stats (§9). The map's ward/grid aggregates may not need it (GiST on `deeds.location` + `area_id` is usually enough for a single city).
4. **Area-ranking snapshots** (`area_ranking_snapshots` + `_entries`), mirroring `leaderboard_snapshots`, only if we precompute rankings rather than compute live. The rolling windows (7/30/90/365) make live computation heavier than the existing monthly boards, so snapshots are likely here. → **PO Decision Q7 (live vs. snapshot for rankings)**.

**No change** to `deeds`, `feed`, `scoring` core tables, enums, or existing migrations. Region centroids come from `ST_Centroid(areas.boundary)` computed on read (no migration); city/state/country map placement, if needed, uses the centroid of their child wards (no stored geometry) — unless Q4 adds a boundary dataset.

---

## 6. Clustering & heatmap strategy

- **Two-tier, zoom-driven, server-side binning** (never ship raw points to the client):
  - **Low/medium zoom → ward choropleth + centroid cluster bubbles.** Ward is already public granularity, so this tier is privacy-trivial: colour/size each ward by its filtered deed count; a bubble at `ST_Centroid(boundary)` shows the number.
  - **High zoom → grid binning** (`ST_SnapToGrid` at a zoom-dependent cell size from config) with a **minimum-count threshold per cell**; sub-threshold cells are merged up to ward level or suppressed.
- **Heatmap** is rendered client-side from the **aggregated cell centroids weighted by count** — never from raw deed points. This keeps the heatmap privacy-safe by construction.
- **Dynamic recalculation:** the client requests `/api/geo/aggregates` for the current `bbox`+`zoom`+filters; the server returns pre-binned cells. `bbox` is clamped to a minimum size and snapped to the grid so narrowing the viewport can't triangulate a point.
- **Caching/precompute** (§9): default/no-filter views per period are the hot path and are snapshot-cached (like `leaderboard` boards); filtered views compute live under rate limits. → ties to Q7.

---

## 7. Scatter-plot implementation (anonymous, privacy-displaced points)

**A dot is a verified deed, never a user** (Revision 2026-12-02). The scatter layer shows *where* anonymous good-deed activity happens, never *who* did it. Two rules make this structural:

**(a) No identity is ever attached or reachable.** The points API returns no `deed_id`, no contributor id/handle/name/avatar, and nothing that resolves to the public deed page or any identity-bearing endpoint. The anonymous card is delivered inline with the dot, so clicking a dot needs no second request and there is no identifier to pivot on. Contributor identity is kept in a completely separate code path from the geographic surface (§4.1): the `geo` points read never selects or joins user identity columns.

**(b) The true coordinate never egresses and cannot be reconstructed.** The real `deeds.location` stays inside the `deeds` module. The display point is computed there and is **independent of the true coordinate** (not `true + offset`, which would be invertible) — see Q5. The map therefore shows deeds at an approximate, unreconstructable location.

- **Eligibility:** only **listed + verified** deeds (feed gate). Excludes pending/withdrawn/rejected/removed/held, self-logged, and party-hidden deeds automatically.
- **Display-coordinate method — Q5 (revised):**
  - (A, **recommended**) **Ward-bounded anonymized placement:** the display point is a deterministic pseudo-random location *inside the deed's ward*, derived from `deed_id` **only** and **not from the true coordinate**. Stable across requests (can't be averaged away), unreconstructable by construction (the original is never an input), and needs no coordinate egress at all. Granularity = "somewhere in this ward."
  - (B) **Coarse grid-snap of the true point** (≥ ~500 m `ST_SnapToGrid` + min-count per cell): keeps more real spatial truth but at reduced precision; within-cell position is discarded so the exact point can't be recovered. Weaker than A against a motivated attacker.
  - (C) **Ward-centroid only:** all dots stack at the centroid; rely on count bubbles. Max privacy, least "scatter" feel.
- **Per-ward threshold:** a ward shows individual dots only with ≥ `k` eligible deeds in the window; otherwise it collapses to the aggregate bubble (prevents single-deed identification).
- **Per-doer cap (server-side only):** at most *n* dots per doer per ward per window — computed inside `deeds` using identity that never leaves the DB — to blunt pattern-of-life/home inference from one person's repeated deeds. The cap is an internal privacy control; the doer is never named in the output.
- **Anonymous card (inline):** `category` + `category_label`, `approx_area_name` (ward name — already public granularity), `verified_date`, **impact band** (quantile band, never the private point value — D69), optional **beneficiary band** (coarse buckets, only when safe; `beneficiaries_count` is self-reported and nullable, so suppressed when thin). Nothing else.
- **Sensitive categories** (e.g. `medical_help`): shown aggregate-only (no individual dots) or with coarser placement — **Q6**.

---

## 8. Privacy & security threat analysis

Design invariants (both mandatory, per the 2026-12-02 clarification): **(i) the API must never return, and must never let a client reconstruct, a deed's true location; (ii) the geographic surface must never return or make reachable any contributor identity — a dot is a deed, never a person.** These apply uniformly to scatter, clusters, heatmaps, area rankings and all geo APIs. Threats and mitigations:

| # | Threat | Mitigation |
|---|---|---|
| T1 | Re-identification from precise coordinates | True `deeds.location` never egresses; only aggregates or deterministically-displaced display points leave `deeds`. No `ST_AsGeoJSON` on raw points. |
| T2 | Triangulation by manipulating `bbox`/`zoom` across requests | Display point is **stable per deed** (refetching/averaging yields the same point) and, under Q5-A, **independent of the true coordinate** so there is nothing to triangulate; `bbox` clamped to a min size and grid-snapped; aggregates returned per fixed cell, not per query window. |
| T3 | Home-address / pattern-of-life inference from one doer's repeated points | Per-doer per-ward point cap; no doer identity on map points; optional exclude-own-home-ward heuristics. → Q6 covers sensitive handling. |
| T4 | Sensitive-location inference (medical, etc.) | Sensitive categories: coarser displacement or aggregate-only (Q6). |
| T5 | Disclosure via small aggregates (a cell/ward with 1 deed) | Minimum-count threshold per cell/ward (reusing the existing `min_distinct_*` precedent); sub-threshold cells suppressed or merged upward. |
| T6 | Exposure of private/self-logged or non-public deeds | Only `listed + verified` feed-gated deeds are eligible; `self_logs` are a separate table never read. |
| T7 | Leakage of withdrawn/held/rejected deeds | Live `Deed.status==VERIFIED` recheck (feed pattern) + ledger reconciliation; holds (`PrizeHold`) drop a deed from rankings via `counts_for_prize_rank`. |
| T8 | Personal points exposure via rankings/stats | Only aggregate area scores + bands exposed; individual points stay private (D69); "impact" shown as bands/area-sums, never a person's point total. |
| T9 | Unauthorised / abusive access | All geo endpoints require `CurrentUser` (match leaderboards); per-user + per-IP rate limits with config specs; `bbox`/zoom validated and clamped; filters are enum/range-validated server-side (no raw SQL from params). |
| T10 | Device/IP hash or phone leakage | Not touched — M6d reads none of them; D95/D106 unchanged. |
| T11 | **Contributor identity via a dot** — reading a name/handle/avatar off a point, or pivoting a returned `deed_id` to `/d/:id` or a profile to learn who did a deed | Geo points/aggregates carry **no identity and no `deed_id`/link**; the anonymous card is inline (§7a); the `geo` identity-free read never joins user columns; no geo response resolves to an identity-bearing endpoint. |
| T12 | **Reconstructing the original coordinate** from a display point (e.g. inverting a `true+offset` scheme) | Q5-A display point is a pseudo-random in-ward location **derived from `deed_id` only, with the true coordinate never an input** — nothing to invert. (Q5-B relies instead on coarse grid-snap + min-count, which discards within-cell position.) |
| T13 | Identity inference from a 1-deed ward or a one-contributor cell/area | Per-ward dot threshold + per-cell min-count + minimum-contributor threshold on rankings; sub-threshold geography collapses to a coarser aggregate. |

A separate **`docs/M6D-SEC.md`** security review (matching the M5/M6B/M6C convention: high/medium/low findings) is part of the implementation, written against the built code before merge.

---

## 9. Performance & scalability

- **Indexes already present:** GiST on `deeds.location`, `areas.boundary`; `points_ledger` board index `(period_month, region_id, user_id) WHERE doer AND counts_for_prize_rank`.
- **Likely additions:** an index on `deeds (area_id, verified_at) WHERE status='verified'` for the rolling-window area aggregates; possibly a functional index for grid binning.
- **Precompute** the hot paths (default/no-filter views per period; area rankings) via a **Procrastinate periodic job** (`geo.refresh_aggregates`, `queueing_lock`, config refresh interval) writing to the Tier-B aggregate/snapshot tables — exactly the proven `scoring.refresh_leaderboards` pattern. Filtered/ad-hoc views compute live under rate limits with short HTTP cache headers.
- **Rolling windows (7/30/90/365)** are heavier than the existing monthly boards; this is the main scalability driver and the reason snapshots (Tier B) are likely needed for rankings (Q7).
- **City-scale reality:** one city (Bangalore, 369 wards). Live aggregation over a single city's verified deeds with the existing indexes is likely fine for the map tiers; the rolling-window stats/rankings are where precompute pays off.

---

## 10. Area-wise rankings — methodology (brief §10)

**This is a new aggregation axis.** The existing leaderboards rank **members within a region**; the brief wants to rank **regions against each other** ("which area does the most good"). None of the needed pieces (area-vs-area score, rolling windows, population normalization, rank-change) exist today — but `points_ledger.region_id` + `region_closure` + `region_ancestor_map` are the reusable substrate, and the existing impact scoring is reused unchanged.

**Levels:** area-within-city, city-within-state, state-within-country, country (closure roll-up; higher levels limited by data, see Q4). **Periods:** 7/30/90/365-day + all-time, IST boundaries.

**Fair composite score (proposed; weights are config, PO-tunable — Q8).** For a region in a period, from the scoring ledger (doer rows, `counts_for_prize_rank`, rolled to the level):
- **V** = counted verified deeds (volume)
- **I** = Σ doer impact points (existing scoring — reused, not re-invented)
- **C** = distinct contributors (doers)
- **B** = Σ `beneficiaries_count` where present (reliability-flagged; nullable)
- **S** = sustainability/consistency = distinct active IST days in the window (rewards steady contribution over a one-day spike)

`area_score = w_v·log(1+V) + w_i·log(1+I) + w_c·log(1+C) + w_b·log(1+B) + w_s·(S/period_days)`

- **Diminishing returns (log scaling)** so a huge-volume area can't simply dominate; **contributor breadth (C)** and **consistency (S)** are first-class, which structurally favours broad, sustained community effort over raw volume — the brief's fairness goal.
- **Minimum sample threshold:** a region is ranked only with ≥ `min_deeds` and ≥ `min_contributors` in the window (reusing the `min_distinct_*` precedent); otherwise shown as "building momentum," not ranked. This also prevents tiny-sample flukes.
- **Population normalization:** the brief asks for it "where reliable population data exists." **There is no population data in the system today.** Options — **Q4/Q9**: (a) ship **without** population normalization (the log-scaling + contributor/consistency emphasis already curbs big-area dominance), or (b) add a ward/city population reference dataset (reliability + sourcing caveats) and divide volume terms by population. Recommendation: **(a) for v1**, revisit with real population data later.

**Fairness/integrity (all reused):** `counts_for_prize_rank` already dedupes same-act inflation, excludes reporter rows, and drops held/rejected deeds; withdrawals/reversals flow through ledger reconciliation; IST periods; personal points never exposed (only aggregate area score + bands). **Anonymity (2026-12-02):** the geographic rankings expose only aggregate counts/score/bands per *area* — **no contributor identities, names, handles, avatars or profile links**, and "unique contributors" is a count only. This is a separate surface from the existing *member* leaderboards (which name people); the two never cross here. **Rank-change** = compare each region's rank to the previous equal-length window (net-new, straightforward once snapshots exist).

**Recognition, not competition (brief principle):** surface "leading," "most-improved" (biggest positive rank-change), and "consistent contributor" (high S over multiple periods) framings. **No points, prizes, or incentives tied to area rank** — purely recognitional.

**Map ↔ leaderboard integration:** selecting a city shows its area rankings; selecting/clicking an area highlights its geography and opens its ranking detail; selecting a ranking entry zooms the map to that area. One shared filter/period state drives both (frontend).

---

## 11. Testing strategy

- **Backend unit:** aggregation SQL correctness; privacy transform **determinism** (same `deed_id` → same displaced point) and **in-ward containment**; threshold suppression; IST period boundaries; fair-score formula; rank-change.
- **Property/invariant tests:** no endpoint ever returns a coordinate matching `deeds.location`; every returned point lies within its ward; under Q5-A the display point is a pure function of `deed_id` (independent of the true coordinate); sub-threshold cells never appear; withdrawn/held/rejected/self-logged never appear; narrowing `bbox` never yields a finer point.
- **Anonymity invariants (executable):** no geo response (points, aggregates, heatmap cells, stats, area rankings) contains any user id/handle/display-name/avatar, nor a `deed_id` or URL that resolves to `/d/:id` or any identity-bearing endpoint; the `geo` identity-free read joins no user table; fuzzing filters/bbox/zoom never surfaces an identifier.
- **API tests:** auth required; rate limits bite; `bbox`/zoom/filter validation + clamping; filter-injection safety; shapes carry no points/ranks beyond bands.
- **Architecture tests:** update `test_architecture.py` allow-lists for the new `geo` module and the new `deeds.service`/`scoring` reads; prove `scoring` still can't import `feed`.
- **Frontend:** map component mounts and renders layers; filter changes refetch and update map+clusters+heatmap+stats together; clicking a point routes to `/d/:id`; map↔leaderboard selection sync; tests via the existing `fetch`-spy `mockApi` pattern (no MSW).
- **QA-rules suite:** a `qaGeo` suite pinning the privacy invariants as executable rules (mirrors `qaScoring`).
- **Security review:** `docs/M6D-SEC.md` before merge.

---

## 12. What already exists vs. what's new

**Reuse as-is:** PostGIS + ward polygons + `deeds.location`; `regions`/`region_closure`/roll-up helpers; `deeds.area_id` resolution; feed visibility gate + public deed page `/d/:id`; `points_ledger` impact + `counts_for_prize_rank` + region_id; config/jobs/events/auth/rate-limit/snapshot patterns; frontend `features/<name>` + TanStack Query + `lib/api.ts` + test harness.

**Build new:** map/stats endpoints (`geo` module); privacy transform read in `deeds.service` (displacement, thresholds); `geo` config namespace; map frontend (library + layers); scatter/heatmap/cluster; filters + stats panel; **area-vs-area ranking** (composite score, rolling windows, rank-change) in `scoring`; rankings UI + map integration; optional aggregate/snapshot tables + refresh job; `docs/M6D-SEC.md`; architecture-test allow-list updates.

---

## 13. Milestone breakdown & dependencies

| Phase | Deliverable | Depends on |
|---|---|---|
| **M6d-0** | This design + PO decisions (Q1–Q10) | — |
| **M6d-1** | `geo` module skeleton + `deeds.service` privacy-safe reads (ward GeoJSON, area aggregates, displaced points) + `geo` config + architecture-test updates; **no coordinates egress** | Q1 (indirect), Q3, Q5, Q6 |
| **M6d-2** | Map frontend: library + basemap + ward choropleth + cluster bubbles + zoom; reads aggregates | Q1, Q2, M6d-1 |
| **M6d-3** | Heatmap + privacy-displaced scatter + deed-link; thresholds | M6d-1, M6d-2, Q5, Q6 |
| **M6d-4** | Filters (7/30/90/365, category, impact, area, city) + statistics panel; shared filter state | M6d-1..3 |
| **M6d-5** | Area-wise rankings backend: composite score, rolling windows, rank-change, (snapshots if Q7=snapshot) | Q7, Q8, Q9 |
| **M6d-6** | Rankings UI + map↔leaderboard integration | M6d-4, M6d-5 |
| **M6d-7** | Perf/caching (refresh job, indexes), `docs/M6D-SEC.md`, QA suite, full validation | all |

Critical path: M6d-1 → 2 → 3/4 (map) and M6d-5 → 6 (rankings) can run partly in parallel after M6d-1. Security + perf (M6d-7) gates merge.

---

## 14. Decision log — questions for the PO

**APPROVED 2026-12-02: PO accepted all recommended options (Q1=A MapLibre GL, Q2=A OpenFreeMap + Protomaps fallback, Q3=A new `geo` module, Q4=A Area+City + name-only state/country, Q5=A ward-bounded anonymized placement, Q6=A sensitive categories aggregate-only, Q7=A precompute + live filtered, Q8 composite inputs with config weights, Q9=A no population adjustment in v1, Q10=A signed-in only) and directed that the full anonymity requirements (Revision 2026-12-02) be preserved. Implementation proceeding on branch `m6d-geo-design`.**

House format: pick A–D (pros/cons noted); **bold = architect's recommendation**.

- **Q1 — Map library.** (A, **rec.**) MapLibre GL via `react-map-gl` — all layers native, free tiles, GPU. (B) Leaflet + plugins — simplest, raster, plugin-based. (C) d3-geo SVG ward choropleth — no tiles/dependency, most privacy-conservative, but no basemap pan/zoom. (D) deck.gl over MapLibre — overkill now.
- **Q2 — Tile source.** (A, **rec.**) OpenFreeMap public vector tiles, with (B) self-hosted Protomaps PMTiles as the zero-egress fallback. (C) OSM raster (Leaflet path). (D) No basemap (d3 choropleth).
- **Q3 — Module placement.** (A, **rec.**) New `geo` module composing `deeds`+`feed`; rankings in `scoring`. (B) Extend `feed` with the map; rankings in `scoring`. (C) Single new module doing both (would need careful boundary handling).
- **Q4 — Geographic levels for v1.** (A, **rec.**) Area + City fully (map + rankings); State/Country rankings roll up by name only, no map polygons. (B) Area only for v1. (C) Add a State/Country boundary dataset now (more scope).
- **Q5 — Display-coordinate method** (full anonymity is now a *fixed* requirement, not a question — see Revision 2026-12-02; this only picks how the approximate location is produced). (A, **rec.**) Ward-bounded anonymized placement — pseudo-random in-ward point derived from `deed_id` only, independent of the true coordinate (unreconstructable by construction). (B) Coarse grid-snap of the true point (≥ ~500 m) + min-count — keeps more spatial truth, weaker. (C) Ward-centroid only — max privacy, least "scatter" feel.
- **Q6 — Sensitive categories.** (A, **rec.**) Configurable sensitive-category list rendered aggregate-only (no individual points); others get in-ward jitter. (B) Coarser jitter for sensitive categories but still plotted. (C) Treat all categories the same.
- **Q7 — Rankings/aggregates: live vs. precompute.** (A, **rec.**) Precompute default views + rankings via a periodic snapshot job (proven leaderboard pattern); filtered views live under limits. (B) Fully live (simpler, heavier at read). 
- **Q8 — Fair-score weights.** Confirm the composite inputs (volume, impact, contributors, beneficiaries, consistency) and that weights live in versioned config (PO-tunable without a deploy). Any input to drop/add?
- **Q9 — Population normalization.** (A, **rec.**) Ship v1 **without** population adjustment (log-scaling + breadth/consistency already curb big-area dominance); revisit with real data. (B) Add a population dataset now (sourcing + reliability caveats).
- **Q10 — Visibility of the map itself.** (A, **rec.**) Signed-in only (match leaderboards). (B) Public (no auth) — larger exposure surface; would need stricter thresholds and its own rate limits.

---

### Appendix — key source references
- Geo/PostGIS: `deeds/models.py` (Region, RegionClosure, Area, Deed, QrScan), `deeds/_areas.py`, `deeds/_common.py`, `deeds/service.py` (region helpers), `deeds/data/bangalore_areas.geojson`, migrations `0001/0013/0017/0019`.
- Visibility: `feed/_access.py`, `feed/_reads.py` (`public_deed`), `feed/router.py` (`GET /api/public/deeds/{id}`), frontend `/d/:id` `PublicDeedPage.tsx`.
- Scoring/ledger: `scoring/_ledger.py`, `scoring/_leaderboard.py`, `scoring/models.py` (`points_ledger`, snapshots), `scoring/_limits.py`, migration `0020`.
- Cross-cutting: `core/runtime_config.py`, `core/ratelimit.py`, `core/jobs.py`, `core/events.py`, `core/security.py`, `modules/registry.py`, `tests/test_architecture.py`.
- Frontend: `frontend/package.json`, `frontend/src/features/scoring/*`, `frontend/src/lib/api.ts`, `frontend/src/app/routes.tsx`, `frontend/src/test/utils.tsx`.
