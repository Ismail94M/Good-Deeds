"""SEC6C follow-ups (docs/M6C-SEC.md Response): per-visitor limits behind a trusted proxy (M2),
HEAD on the public routes, scrubbing on account deletion (L3) and the City-aware Kindness Hero
explanation (note a)."""

import re
from collections.abc import AsyncIterator
from datetime import date

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.storage import MemoryStorage
from app.main import app
from app.modules.identity.service import UserAnonymised
from app.modules.scoring.models import TitleLevel
from app.modules.showcase import _render
from app.modules.showcase._selection import hero_text
from app.modules.showcase.models import RevokeReason
from tests.deeds.helpers import make_member
from tests.showcase.helpers import (
    create,
    give_title,
    publish_showcase,
    render,
    run_showcase,
    share_row,
)

pytestmark = pytest.mark.usefixtures("storage")


async def _client_from(session: AsyncSession, peer: str) -> AsyncClient:
    async def _session() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_session] = _session
    return AsyncClient(
        transport=ASGITransport(app=app, client=(peer, 40000)), base_url="http://test"
    )


async def test_forwarded_visitors_get_separate_buckets_behind_a_trusted_proxy(
    client: AsyncClient, session: AsyncSession
) -> None:
    """SEC6C-M2: through the proxy (a trusted loopback peer), each visitor has their own
    ``rate_page_ip`` bucket, so one client can't take share pages down for everyone."""
    me = await make_member(session)
    share = await create(client, me, [{"kind": "tier"}])
    await publish_showcase(session, rate_page_ip="1/60")
    await session.commit()
    url = f"/s/{share['code']}"
    first = await client.get(url, headers={"X-Forwarded-For": "198.51.100.1"})
    other = await client.get(url, headers={"X-Forwarded-For": "198.51.100.2"})
    assert first.status_code == other.status_code == 200
    again = await client.get(url, headers={"X-Forwarded-For": "198.51.100.1"})
    assert again.status_code == 429


async def test_an_untrusted_peer_cannot_spoof_the_header(
    client: AsyncClient, session: AsyncSession
) -> None:
    me = await make_member(session)
    share = await create(client, me, [{"kind": "tier"}])
    await publish_showcase(session, rate_page_ip="1/60")
    await session.commit()
    url = f"/s/{share['code']}"
    async with await _client_from(session, "203.0.113.7") as outsider:
        first = await outsider.get(url, headers={"X-Forwarded-For": "198.51.100.10"})
        spoofed = await outsider.get(url, headers={"X-Forwarded-For": "198.51.100.11"})
    assert first.status_code == 200
    assert spoofed.status_code == 429  # a new X-Forwarded-For doesn't buy a new bucket


async def test_head_is_supported_and_never_counted(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    """Note c: link-preview bots may probe with HEAD."""
    me = await make_member(session)
    share = await create(client, me, [{"kind": "tier"}])
    await render(session, storage)
    page = await client.head(f"/s/{share['code']}")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in page.headers["content-security-policy"]
    card = await client.head(f"/s/{share['code']}/card.png?v=1")
    assert card.status_code == 200 and card.headers["content-type"] == "image/png"
    assert (await client.head("/s/unknown-code-0000000000/card.png")).status_code == 200
    assert (await share_row(session, share["id"])).view_count == 0
    await client.get(f"/s/{share['code']}")
    assert (await share_row(session, share["id"])).view_count == 1


async def test_account_deletion_scrubs_card_text_at_once(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    """SEC6C-L3: no waiting for the 7-day purge; switched-off shares are scrubbed too."""
    me = await make_member(session)
    live = await create(client, me, [{"kind": "tier"}])
    earlier = await create(client, me, [{"kind": "tier"}], show_name=False)
    await render(session, storage)
    off = await client.post(f"/api/showcase/shares/{earlier['id']}/revoke", headers=me.headers)
    assert off.status_code == 200
    await run_showcase(session, UserAnonymised(user_id=me.user_id))
    for share, reason in ((live, RevokeReason.ACCOUNT_INACTIVE), (earlier, RevokeReason.MEMBER)):
        row = await share_row(session, share["id"])
        assert row.revoked_reason == reason
        state = row.rendered_state or {}
        assert "Deed Tester" not in str(state) and me.handle not in str(state)
        assert state.get("scrubbed") is True
    assert (await client.get(f"/s/{live['code']}/card.png?v=1")).content == (
        _render.neutral_image("og")
    )


def test_hero_explanation_follows_the_title_level() -> None:
    minimums = {"ward": (3, 2), "city": (0, 0)}
    area = hero_text(3, 2, levels=["ward"], minimums=minimums)
    assert "in an area for a completed month" in area
    assert area.endswith("(at least 3 deeds confirmed by at least 2 different people).")
    city = hero_text(3, 2, levels=["city"], minimums=minimums)
    assert "in a city for a completed month." in city and "at least" not in city
    both = hero_text(3, 2, levels=["city", "ward"], minimums=minimums)
    assert "in an area or city" in both
    assert "(Area titles need at least 3 deeds confirmed by at least 2 different people)" in both


async def test_page_explains_a_city_title_as_a_city(
    client: AsyncClient, session: AsyncSession
) -> None:
    me = await make_member(session)
    title = await give_title(session, me, month=date(2026, 9, 1), level=TitleLevel.CITY)
    await session.commit()
    share = await create(client, me, [{"kind": "title", "id": str(title)}])
    html = (await client.get(f"/s/{share['code']}")).text
    (line,) = re.findall(r"<dt>Kindness Hero</dt>\s*<dd>([^<]*)</dd>", html)
    assert "in a city for a completed month" in line and "in an area" not in line
