"""PT-002: NUL bytes and lone UTF-16 surrogates become a clean 422 (or a 404 for a handle
lookup), never an unhandled 500."""

import json
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity import service
from tests.identity.helpers import signup, signup_payload

BAD = ["with-nul\x00end", "lone-surrogate\ud800end"]


async def _post_raw(
    client: AsyncClient, url: str, body: dict[str, Any], headers: dict[str, str] | None = None
) -> Response:
    """Send a pre-serialised JSON body. A lone surrogate can't go through httpx's own JSON
    encoder (UTF-8), so we escape it to ``\\uXXXX`` with ``ensure_ascii`` the way a real client
    would on the wire; the server decodes it back to the hostile character."""
    content = json.dumps(body)  # ensure_ascii=True → \u0000 / \ud800 escapes
    return await client.post(
        url, content=content, headers={"content-type": "application/json", **(headers or {})}
    )


@pytest.mark.parametrize("bad", BAD)
async def test_signup_rejects_unsafe_display_name(client: AsyncClient, bad: str) -> None:
    response = await _post_raw(client, "/api/auth/signup", signup_payload(display_name=bad))
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("bad", BAD)
async def test_login_rejects_unsafe_password(client: AsyncClient, bad: str) -> None:
    response = await _post_raw(
        client, "/api/auth/login", {"email": "someone@example.com", "password": bad}
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("bad", BAD)
async def test_patch_me_rejects_unsafe_bio(client: AsyncClient, bad: str) -> None:
    s = await signup(client)
    response = await client.patch(
        "/api/users/me",
        content=json.dumps({"bio": bad}),
        headers={"content-type": "application/json", **s.headers},
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
async def test_handle_lookup_is_not_a_500(session: AsyncSession, bad: str) -> None:
    # A NUL / lone surrogate in a {handle} path param is simply "no such user", not a crash.
    assert await service.get_user_by_handle(session, bad) is None
