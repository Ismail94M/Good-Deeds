"""PT-001: defence-in-depth response headers, scoped so the public share page isn't broken."""

from httpx import ASGITransport, AsyncClient

from app.main import app


async def test_api_responses_carry_security_headers() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/this-route-does-not-exist")
    headers = response.headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"
    assert "no-store" in headers.get("cache-control", "")
    assert headers["cross-origin-opener-policy"] == "same-origin"
    assert headers["cross-origin-resource-policy"] == "same-origin"


async def test_root_responses_get_plain_hardening_but_not_isolation() -> None:
    # /openapi.json is served at the root (not /api). The share page + OG image live at the root
    # too and must stay embeddable/cacheable for LinkedIn, so no CORP/COOP/no-store there.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/openapi.json")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "cross-origin-resource-policy" not in response.headers
    assert "no-store" not in response.headers.get("cache-control", "")
