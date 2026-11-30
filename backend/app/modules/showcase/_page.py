"""The public share page ``/s/{code}`` (D128, D136, §3.4, §7).

A plain HTML document: every value is escaped, there are no scripts, and the only style is one
fixed block allowed by its hash in the CSP. It carries the share's Open Graph tags (LinkedIn's
crawler doesn't run JavaScript) and ``twitter:card`` ``summary_large_image``. Unknown and
switched-off codes get the same neutral page, which depends only on the code text, so the
answer never tells whether a code exists (no oracle).
"""

import base64
import hashlib
from html import escape

from app.modules.showcase._content import CardContent
from app.modules.showcase._selection import og_description, og_title
from app.modules.showcase.schemas import Explanation

NEUTRAL_TITLE = "Good Deeds"
NEUTRAL_DESCRIPTION = "A social feed of good deeds, witnessed and recognised by the community."
NEUTRAL_MESSAGE = "This page is no longer available"

STYLE = """
:root{color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:#eef2fe;color:#0f172a;font:16px/1.5 system-ui,-apple-system,"Segoe UI",
Roboto,"Noto Sans",sans-serif}
main{max-width:720px;margin:0 auto;padding:24px 16px 48px}
.brand{font-weight:700;color:#3659e3;font-size:20px;text-decoration:none}
.card{background:#fff;border-radius:20px;padding:20px;margin-top:16px}
.card img{display:block;width:100%;height:auto;border-radius:12px}
h1{font-size:24px;line-height:1.3;margin:16px 0 4px}
.place{color:#475569;margin:0}
ul.items{padding-left:20px;margin:12px 0 0}
ul.items li{margin:4px 0;font-weight:600}
h2{font-size:18px;margin:0 0 8px}
dl{margin:0}
dt{font-weight:600;margin-top:12px}
dd{margin:2px 0 0;color:#334155}
.more{display:inline-block;margin-top:16px;color:#3659e3;font-weight:600}
.note{color:#64748b;font-size:14px;margin-top:16px}
.gone{text-align:center;padding:48px 20px}
""".strip()

_STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
CSP = (
    "default-src 'none'; img-src 'self'; "
    f"style-src 'sha256-{_STYLE_HASH}'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def headers(robots: str) -> dict[str, str]:
    return {
        "Content-Security-Policy": CSP,
        "Cache-Control": "no-store",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "X-Robots-Tag": robots,
    }


def _e(value: str) -> str:
    return escape(value, quote=True)


def _head(
    *, title: str, description: str, url: str, image: str, robots: str, image_alt: str
) -> str:
    tags = [
        ("og:type", "website"),
        ("og:site_name", "Good Deeds"),
        ("og:title", title),
        ("og:description", description),
        ("og:url", url),
        ("og:image", image),
        ("og:image:width", "1200"),
        ("og:image:height", "627"),
        ("og:image:alt", image_alt),
    ]
    metas = "\n".join(f'<meta property="{k}" content="{_e(v)}">' for k, v in tags)
    return f"""<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="{_e(robots)}">
<title>{_e(title)}</title>
<meta name="description" content="{_e(description)}">
{metas}
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{_e(title)}">
<meta name="twitter:description" content="{_e(description)}">
<meta name="twitter:image" content="{_e(image)}">
<link rel="canonical" href="{_e(url)}">
<style>{STYLE}</style>
</head>"""


def neutral_page(*, base_url: str, code: str, robots: str) -> str:
    """The same page for unknown, switched-off and unavailable shares (only the code differs,
    and only when it is well-formed; ``code`` is "" otherwise)."""
    url = f"{base_url}/s/{code}" if code else f"{base_url}/"
    image = f"{base_url}/s/{code}/card.png" if code else f"{base_url}/og-logo.png"
    head = _head(
        title=NEUTRAL_TITLE,
        description=NEUTRAL_DESCRIPTION,
        url=url,
        image=image,
        robots=robots,
        image_alt="Good Deeds",
    )
    return f"""<!doctype html>
<html lang="en">
{head}
<body>
<main>
<a class="brand" href="{_e(base_url)}/">Good Deeds</a>
<div class="card gone">
<h1>{NEUTRAL_MESSAGE}</h1>
<p class="place">{_e(NEUTRAL_DESCRIPTION)}</p>
</div>
</main>
</body>
</html>
"""


def share_page(
    *,
    base_url: str,
    code: str,
    card_version: int,
    content: CardContent,
    explanations: list[Explanation],
    robots: str,
) -> str:
    url = f"{base_url}/s/{code}"
    image = f"{base_url}/s/{code}/card.png?v={card_version}"
    title = og_title(content)
    description = og_description(content)
    head = _head(
        title=title,
        description=description,
        url=url,
        image=image,
        robots=robots,
        image_alt=f"Good Deeds card for {content.display_name}",
    )
    items = "\n".join(f"<li>{_e(i.label)}</li>" for i in content.items)
    place = f'<p class="place">{_e(content.place)}</p>' if content.place else ""
    terms = "\n".join(f"<dt>{_e(x.term)}</dt>\n<dd>{_e(x.text)}</dd>" for x in explanations)
    more = (
        f'<a class="more" href="{_e(base_url)}/u/{_e(content.handle)}">See on Good Deeds</a>'
        if content.handle
        else ""
    )
    picture = (
        f'<img src="/s/{_e(code)}/card.png?v={card_version}" width="1200" height="627" '
        f'alt="{_e(f"Good Deeds card for {content.display_name}")}">'
        if card_version > 0
        else ""
    )
    return f"""<!doctype html>
<html lang="en">
{head}
<body>
<main>
<a class="brand" href="{_e(base_url)}/">Good Deeds</a>
<div class="card">
{picture}
<h1>{_e(content.display_name)}</h1>
{place}
<ul class="items">
{items}
</ul>
{more}
</div>
<div class="card">
<h2>What this means</h2>
<dl>
{terms}
</dl>
<p class="note">This page is live: it shows only what is still true on Good Deeds today. A
screenshot or a copy elsewhere proves nothing on its own.</p>
</div>
</main>
</body>
</html>
"""
