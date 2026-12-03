# Public SEO & privacy-safe Bangalore impact page

Make Good Deeds discoverable by Google and Bing and show Bangalore's collective impact, while
keeping every individual contributor's identity and activity out of the index. Aggregate totals
only — never a name, handle, photo, phone, email, deed text, location, or any user/deed id.

## 1. Approach (why hybrid)

The app is a Vite SPA whose `index.html` deliberately carries only generic metadata (privacy Q40),
and the project's working assumption is that crawlers may not run JavaScript. Rather than migrate
to SSR, this feature reuses the proven **showcase pattern** (M6C `/s/{code}`): a module's
`root_router` serves plain HTML at the web origin.

- **`/impact/bangalore`, `/robots.txt`, `/sitemap.xml`** are **server-rendered by the backend** —
  fully crawler-visible with no JavaScript. This is the SEO centrepiece (the data page) and the
  machine-readable discovery files.
- **`/` (welcome) and `/guidelines`** stay React pages and gain per-route metadata through a tiny
  no-dependency `<Seo>` component (title, description, canonical, Open Graph, `robots`), plus
  Organization/WebSite JSON-LD on the welcome page. Modern Googlebot/Bingbot render JS and read
  these. `index.html` ships a default `noindex, follow`, so any page that does **not** opt in
  stays out of the index — privacy-first by default.

No framework migration, no new runtime dependency, no database migration.

## 2. Public pages (indexable)

| URL | Served by | Robots |
| --- | --- | --- |
| `/` | SPA (`WelcomePage`, `<Seo>`) | `index, follow` |
| `/guidelines` | SPA (`CommunityGuidelinesPage`, canonical `/guidelines`) | `index, follow` |
| `/impact/bangalore` | Backend HTML (`seo` module `root_router`) | `index, follow` (`<meta>` + `X-Robots-Tag`) |

`/guidelines` reuses the existing community-guidelines content (no duplicate page); the old
`/community-guidelines` route still works and declares the same `/guidelines` canonical.

Every other route — profiles (`/u/...`), deeds (`/d/...`, `/deeds/...`, `/me/deeds/...`),
leaderboards, settings, QR, reviews, notifications, admin — inherits the `index.html`
`noindex, follow` default and never opts in, so it is not indexed. `follow` is kept so crawlers
still traverse links to the public pages.

## 3. Bangalore monthly impact

**Endpoint (JSON, public, no auth):** `GET /api/public/impact/bangalore` →
`{city, month, year, month_label, verified_deeds, people_helped, active_areas, as_of}`.
**Page (HTML):** `GET /impact/bangalore` renders the same totals.

**Calculation** (`deeds.service.monthly_impact`, reused by the `seo` module):

- Window: the current **IST** calendar month (`deeds.ist_month`), `[start, end)` on `verified_at`.
- `verified_deeds`: deeds with `status = 'verified'` **and** `counts_for_points` (so reporter ≠
  doer — witnessed and counted), **excluding** referral credits (`verification_method = referral`,
  a growth credit, not an on-the-ground deed). Pending, unverified, rejected, removed and
  withdrawn are excluded by the status filter; a deed is only rejected when a fraud decision is
  final, so this follows the existing verification/fraud rules.
- `people_helped`: `SUM(COALESCE(beneficiaries_count, 1))` over those deeds — every good deed
  helped at least one person. It is the number of **beneficiaries reached**, not de-duplicated
  unique people (the data cannot link a person across deeds; see Limitations).
- `active_areas`: `COUNT(DISTINCT area_id)` over those deeds (the Bangalore ward hierarchy).
- A month with no verified deeds returns zeros — a valid empty state. The totals update
  automatically as deeds become verified (every request recomputes; responses are
  `Cache-Control: public, max-age=900`).

**Privacy:** the query returns only three integers + the month label. It never selects, groups by,
or exposes a user, a deed, an area id/name, a location, free text, or any identifier, and the HTML
renders nothing else. Totals are city-wide (large aggregates over 369 wards), so no small bucket
can identify an individual.

## 4. Indexing mechanics

- **Default**: `index.html` has `<meta name="robots" content="noindex, follow">`.
- **Opt-in**: the three public pages set `index, follow` (via `<Seo>` for the SPA pages, via the
  server response `<meta>` **and** `X-Robots-Tag` header for the backend page).
- `<Seo>` resets robots to `noindex, follow` when a public page unmounts, so client-side
  navigation from a public to a private page re-applies the safe default.
- `robots.txt` blocks nothing, so crawlers can reach every page and read its per-page `noindex`
  (de-indexing is done by the pages, never by robots.txt).

## 5. Sitemap & robots

- `GET /sitemap.xml`: exactly `/`, `/guidelines`, `/impact/bangalore`, absolute against
  `GD_WEB_BASE_URL`, each with `<lastmod>`. No profiles, deeds, leaderboards or private routes.
- `GET /robots.txt`: `User-agent: *` / `Allow: /` and `Sitemap: <base>/sitemap.xml`. No
  `Disallow` (it must not hide the pages whose `noindex` Google needs to see), and it does not
  block JS/CSS/assets.

## 6. Structured data

Organization + WebSite JSON-LD (real configured name/URL/logo, no individual data): static-safe on
the backend impact page, and injected by `<Seo>` on the welcome page. No `Person` or contributor
schema anywhere.

## 7. Deployment

- **Database migrations:** none.
- **New dependencies:** none.
- **Environment:** `GD_WEB_BASE_URL` must be the production canonical origin (e.g.
  `https://gooddeeds.example`) — it drives every absolute URL in the sitemap, robots.txt and the
  impact page's canonical/OG. The SPA's canonical/JSON-LD use the serving origin at runtime, so no
  extra frontend env var is required.
- **Reverse proxy (production):** route `/api`, `^/s/`, `^/impact/`, `/robots.txt` and
  `/sitemap.xml` to the API; everything else to the SPA. (Vite's dev proxy already does this.)
- **What to deploy:** backend (new `seo` module + the `deeds.service.monthly_impact` read) and
  frontend (the `<Seo>` component, `index.html` default, welcome/guidelines metadata, the
  `/guidelines` route).

### Verify after deploy

- `curl -s https://<domain>/robots.txt` → shows `Allow: /` and the `Sitemap:` line.
- `curl -s https://<domain>/sitemap.xml` → exactly the three `<loc>` URLs on the production domain.
- `curl -s https://<domain>/impact/bangalore | grep robots` → `index, follow`; the page shows the
  month's totals; `curl -sI` shows `X-Robots-Tag: index, follow`.
- `curl -s https://<domain>/api/public/impact/bangalore` → aggregate JSON only.
- Load `/u/<handle>` (or any private route) and confirm `<meta name="robots">` is `noindex, follow`.

### Google Search Console / Bing (free)

1. Add the property for the production domain in Google Search Console
   (`https://search.google.com/search-console`), verify by DNS TXT or the HTML-file/meta method.
2. **Sitemaps** → submit `sitemap.xml`.
3. Use **URL Inspection** on `/`, `/guidelines`, `/impact/bangalore` → *Request indexing*.
4. Inspect a private URL (e.g. a profile) and confirm it reports *Excluded by 'noindex' tag*.
5. Optionally repeat in Bing Webmaster Tools (import from Search Console). No ads or paid SEO.

## 8. Tests

Backend (`tests/seo/`): aggregate counts verified+counted only; excludes pending/rejected/
withdrawn/unverified, uncounted and referral deeds; IST-month boundary; empty state; null
beneficiaries count as one; no personal data in the JSON or the HTML; sitemap lists only the three
URLs on the configured domain; robots.txt references the sitemap and blocks nothing; impact page is
indexable and crawler-visible. Frontend (`src/components/Seo.test.tsx`): welcome and guidelines set
`index, follow`; a private page does not; `<Seo>` resets to `noindex` on unmount; `index.html`
ships the `noindex` default.

## 9. Limitations / decisions

- **People helped is beneficiaries reached, not unique people.** `beneficiaries_count` is
  self-reported per deed and the data cannot de-duplicate a person across deeds, so the total can
  double-count a person helped by two deeds. Labelled accordingly; no fabricated unique-people
  figure. (PO decision: sum, null → 1.)
- **`/` and `/guidelines` rely on JS rendering** for their `index` metadata (hybrid decision). The
  data page `/impact/bangalore` is fully server-rendered, and the privacy-critical default is a
  static `noindex`, so the failure mode is only *under*-indexing of two pages by a hypothetical
  no-JS crawler — never a privacy leak.
