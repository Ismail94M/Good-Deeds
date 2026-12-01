"""Security response headers (PT-001).

Adds defence-in-depth headers the pentest and ZAP flagged as missing. Values are set with
``setdefault`` so an endpoint that already sets a header (e.g. the showcase public page's CSP,
or its own Cache-Control) keeps its own value.

Scope matters: the cross-origin **isolation** headers and ``Cache-Control: no-store`` go on
``/api`` responses only. The M6C public share page and its OG card image (served at the root,
`/s/...`) are meant to be fetched and previewed by other origins (LinkedIn), so forcing
``Cross-Origin-Resource-Policy: same-origin`` or ``no-store`` on them would break sharing. The
plain hardening headers (``nosniff``, ``Referrer-Policy``, ``X-Frame-Options``) are safe
everywhere. ``Cross-Origin-Embedder-Policy`` is deliberately not set: ``require-corp`` would
block the cross-origin signed storage images the SPA loads.
"""

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        response: Response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("X-Frame-Options", "DENY")
        if request.url.path.startswith("/api"):
            headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
            headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
            headers.setdefault("Cache-Control", "no-store")
        return response
