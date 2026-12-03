"""Server-rendered HTML/text for the public SEO surface: the Bangalore impact page, robots.txt
and sitemap.xml. Plain documents — every value escaped, no behavioural JavaScript, the only inline
style and the only inline JSON-LD data block allowed by their own CSP hashes. Mirrors the
showcase public-page approach (a crawler sees the content and metadata without running scripts).
"""

import base64
import hashlib
import json
from datetime import datetime
from html import escape

from app.modules.seo.schemas import BangaloreImpact

ORG_DESCRIPTION = (
    "Good Deeds makes everyday kindness visible: a community feed of good deeds that people "
    "witness others doing, verified by the community. Launching in Bangalore."
)
IMPACT_DESCRIPTION = (
    "See how many community-verified good deeds Bangalore has done this month, how many people "
    "were helped, and how many neighbourhoods took part — aggregate totals only, no personal data."
)

STYLE = """
:root{color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:#eef2fe;color:#0f172a;font:16px/1.5 system-ui,-apple-system,"Segoe UI",
Roboto,"Noto Sans",sans-serif}
main{max-width:760px;margin:0 auto;padding:32px 16px 56px}
.brand{font-weight:700;color:#3659e3;font-size:20px;text-decoration:none}
h1{font-size:30px;line-height:1.25;margin:20px 0 4px;text-wrap:balance}
.sub{color:#475569;margin:0 0 24px;font-size:18px}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.stat{background:#fff;border-radius:18px;padding:22px 16px;text-align:center}
.num{font-size:34px;font-weight:800;color:#3659e3;line-height:1.1}
.lbl{color:#334155;margin-top:6px;font-size:14px;font-weight:600}
.empty{background:#fff;border-radius:18px;padding:22px;margin-top:16px;color:#475569;text-align:center}
.note{color:#64748b;font-size:14px;margin-top:24px}
.more{display:inline-block;margin-top:20px;color:#3659e3;font-weight:700;text-decoration:none}
@media(max-width:520px){.stats{grid-template-columns:1fr}.num{font-size:30px}h1{font-size:25px}}
""".strip()

_STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()


def _e(value: str) -> str:
    return escape(value, quote=True)


def _sha(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def _csp(script_hashes: list[str]) -> str:
    scripts = " ".join(f"'sha256-{h}'" for h in script_hashes)
    script_src = f"script-src {scripts}; " if scripts else ""
    return (
        "default-src 'none'; img-src 'self'; "
        f"style-src 'sha256-{_STYLE_HASH}'; {script_src}"
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


def _headers(robots: str, content_type: str, csp: str | None = None) -> dict[str, str]:
    headers = {
        "Content-Type": content_type,
        "Cache-Control": "public, max-age=900",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "X-Robots-Tag": robots,
    }
    if csp is not None:
        headers["Content-Security-Policy"] = csp
    return headers


def _og(url: str, title: str, description: str) -> str:
    tags = [
        ("og:type", "website"),
        ("og:site_name", "Good Deeds"),
        ("og:title", title),
        ("og:description", description),
        ("og:url", url),
        ("og:image", f"{url.rsplit('/impact/', 1)[0]}/og-logo.png" if "/impact/" in url else url),
    ]
    metas = "\n".join(f'<meta property="{k}" content="{_e(v)}">' for k, v in tags)
    return (
        f'<meta name="robots" content="index, follow">\n{metas}\n'
        f'<meta name="twitter:card" content="summary_large_image">\n'
        f'<meta name="twitter:title" content="{_e(title)}">\n'
        f'<meta name="twitter:description" content="{_e(description)}">\n'
        f'<link rel="canonical" href="{_e(url)}">'
    )


def _json_ld(base_url: str) -> str:
    data = [
        {
            "@context": "https://schema.org",
            "@type": "Organization",
            "name": "Good Deeds",
            "url": base_url,
            "description": ORG_DESCRIPTION,
            "logo": f"{base_url}/og-logo.png",
        },
        {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": "Good Deeds",
            "url": base_url,
        },
    ]
    return json.dumps(data, separators=(",", ":"))


def impact_page(base_url: str, impact: BangaloreImpact) -> tuple[str, dict[str, str]]:
    """The public Bangalore monthly impact page and its response headers (index, follow)."""
    url = f"{base_url}/impact/bangalore"
    title = f"Bangalore community impact — {_e(impact.month_label)} | Good Deeds"
    ld = _json_ld(base_url)
    ld_block = f'<script type="application/ld+json">{ld}</script>'
    headers = _headers("index, follow", "text/html; charset=utf-8", _csp([_sha(ld)]))

    if impact.verified_deeds == 0:
        body_stats = (
            '<div class="empty">No community-verified good deeds have been recorded yet this '
            "month. Be the first — every act of kindness counts.</div>"
        )
    else:
        body_stats = f"""<div class="stats">
<div class="stat"><div class="num">{impact.verified_deeds:,}</div>
<div class="lbl">verified good deeds</div></div>
<div class="stat"><div class="num">{impact.people_helped:,}</div>
<div class="lbl">people helped</div></div>
<div class="stat"><div class="num">{impact.active_areas:,}</div>
<div class="lbl">active areas</div></div>
</div>"""

    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{_e(IMPACT_DESCRIPTION)}">
{_og(url, f"Together, Bangalore is making a difference — {impact.month_label}", IMPACT_DESCRIPTION)}
<style>{STYLE}</style>
{ld_block}
</head>
<body>
<main>
<a class="brand" href="{_e(base_url)}">Good Deeds</a>
<h1>Together, Bangalore is making a difference.</h1>
<p class="sub">{_e(impact.month_label)}</p>
{body_stats}
<p class="note">These totals cover community-verified good deeds witnessed by others across
Bangalore this month. Individual people, deeds and locations are never shown.</p>
<a class="more" href="{_e(base_url)}">Join Good Deeds &rarr;</a>
</main>
</body>
</html>"""
    return html, headers


def robots_txt(base_url: str) -> tuple[str, dict[str, str]]:
    """Allow crawling of everything (so crawlers can reach pages and read their per-page robots
    rules) and point to the sitemap. robots.txt is never used to de-index (that is the pages'
    own noindex); it only must not block the JS/CSS the public pages need."""
    body = f"User-agent: *\nAllow: /\n\nSitemap: {base_url}/sitemap.xml\n"
    return body, _headers("noindex", "text/plain; charset=utf-8")


def sitemap_xml(base_url: str, paths: list[str], lastmod: datetime) -> tuple[str, dict[str, str]]:
    """A sitemap of only the approved public pages. No profiles, deeds, leaderboards or private
    routes are ever listed."""
    stamp = lastmod.date().isoformat()
    entries = "\n".join(
        f"  <url><loc>{_e(base_url + p)}</loc><lastmod>{stamp}</lastmod></url>" for p in paths
    )
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}\n"
        "</urlset>\n"
    )
    return body, _headers("noindex", "application/xml; charset=utf-8")
