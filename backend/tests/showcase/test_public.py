"""The public share page and card image (S6, S7; D128, D135, D136; §10 "HTML page",
"Revocation"): OG tags, escaping, no scripts, CSP and robots; neutral answers with no oracle;
images live, held and purged."""

import io
import re
from datetime import UTC, date, datetime, timedelta

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import MemoryStorage
from app.modules.showcase import _images, _render
from app.modules.showcase._shares import new_code
from tests.deeds.helpers import Member, make_member, members
from tests.showcase.helpers import (
    create,
    give_badge,
    give_title,
    hold,
    publish_showcase,
    render,
    share_row,
    verified_deeds,
)

BASE = "http://localhost:5173"


def _neutral(html: str, code: str) -> str:
    return html.replace(code, "CODE")


async def _live_share(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage, me: Member, **flags: object
) -> dict[str, str]:
    witness = await make_member(session)
    await verified_deeds(session, me, witness, 2)
    badge = await give_badge(session, me)
    await session.commit()
    share = await create(
        client,
        me,
        [{"kind": "deed_count"}, {"kind": "badge", "id": str(badge)}],
        **flags,
    )
    assert await render(session, storage) == 1
    return {k: str(v) for k, v in share.items()}


async def test_page_has_og_tags_escaped_and_no_scripts(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    from app.modules.identity.models import User

    user = await session.get(User, me.user_id)
    assert user is not None
    user.display_name = '<script>alert("x")</script> & Co'
    user.city = "Bangalore"
    await session.commit()
    share = await _live_share(client, session, storage, me, show_city=True)
    code = share["code"]

    resp = await client.get(f"/s/{code}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    html = resp.text
    assert "<script" not in html.lower()
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; Co" in html
    og = dict(re.findall(r'<meta property="(og:[a-z:]+)" content="([^"]*)">', html))
    assert og["og:url"] == f"{BASE}/s/{code}"
    assert og["og:image"] == f"{BASE}/s/{code}/card.png?v=1"
    assert og["og:title"].endswith("is recognised for kindness on Good Deeds")
    assert og["og:description"] == "2 verified good deeds · 5 deeds badge"
    assert '<meta name="twitter:card" content="summary_large_image">' in html
    assert "Bangalore" in html
    assert f'href="{BASE}/u/{me.handle}"' in html
    # Security headers.
    csp = resp.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "script-src" not in csp
    assert "'unsafe-inline'" not in csp and "frame-ancestors 'none'" in csp
    assert resp.headers["x-robots-tag"] == "noindex"
    assert '<meta name="robots" content="noindex">' in html
    assert resp.headers["cache-control"] == "no-store"
    # Never points or ranks.
    lowered = html.lower()
    assert "points" not in lowered and "rank" not in lowered


async def test_what_this_means_shows_only_terms_on_the_card(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)
    html = (await client.get(f"/s/{share['code']}")).text
    terms = re.findall(r"<dt>([^<]*)</dt>", html)
    assert terms == ["Verified good deeds", "Badges", "Who verifies"]
    assert "not by Good Deeds staff, an employer or an official body" in html
    assert "Kindness Hero" not in html and "Tier (" not in html

    hero = await give_title(session, me)
    await session.commit()
    second = await create(client, me, [{"kind": "title", "id": str(hero)}, {"kind": "tier"}])
    html = (await client.get(f"/s/{second['code']}")).text
    assert re.findall(r"<dt>([^<]*)</dt>", html) == [
        "Tier (Seed, Sprout, Tree, Forest)",
        "Kindness Hero",
        "Who verifies",
    ]
    assert "at least 3 deeds confirmed by at least 2 different people" in html
    # Before the first render there is no image on the page yet, but the tags are there.
    assert "card.png?v=0" in html and "<img" not in html


async def test_unknown_and_switched_off_codes_get_the_same_neutral_page(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)
    code = share["code"]
    off = await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=me.headers)
    assert off.status_code == 200

    unknown = new_code()
    revoked = await client.get(f"/s/{code}")
    missing = await client.get(f"/s/{unknown}")
    assert revoked.status_code == missing.status_code == 200
    assert _neutral(revoked.text, code) == _neutral(missing.text, unknown)
    assert dict(revoked.headers).keys() == dict(missing.headers).keys()
    assert "This page is no longer available" in revoked.text
    assert "Deed Tester" not in revoked.text and "verified good deeds" not in revoked.text
    og = dict(re.findall(r'<meta property="(og:[a-z:]+)" content="([^"]*)">', revoked.text))
    assert og["og:title"] == "Good Deeds" and "?v=" not in og["og:image"]
    # A malformed code is neutral too, and is never echoed.
    weird = await client.get("/s/%3Cb%3Ehi")
    assert weird.status_code == 200 and "<b>hi" not in weird.text and "&lt;b" not in weird.text


async def test_card_image_versions_and_neutral_image(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)
    code = share["code"]
    neutral = _render.neutral_image("og")

    resp = await client.get(f"/s/{code}/card.png?v=1")
    assert resp.status_code == 200 and resp.headers["content-type"] == "image/png"
    assert resp.content != neutral
    assert resp.headers["cache-control"] == "public, max-age=300"  # SEC6C-L8
    with Image.open(io.BytesIO(resp.content)) as img:
        assert img.size == (1200, 627)
    square = await client.get(f"/s/{code}/card.png?v=1&size=square")
    with Image.open(io.BytesIO(square.content)) as img:
        assert img.size == (1080, 1080)
    for url in (f"/s/{code}/card.png", f"/s/{code}/card.png?v=2", f"/s/{code}/card.png?v=0"):
        other = await client.get(url)
        assert other.status_code == 200 and other.content == neutral, url
    assert (await client.get(f"/s/{new_code()}/card.png?v=1")).content == neutral


async def test_revoke_moves_images_to_held_and_serves_only_neutral_content(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)
    sid = await share_row(session, share["id"])
    live = {_images.live_key(sid.id, 1, s) for s in ("og", "square")}
    assert live <= storage.objects.keys()

    resp = await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=me.headers)
    assert resp.status_code == 200
    held = {_images.held_key(sid.id, 1, s) for s in ("og", "square")}
    assert held <= storage.objects.keys()
    assert not live & storage.objects.keys()
    # Old card_version URLs and the page are neutral; held images have no public route.
    neutral = _render.neutral_image("og")
    assert (await client.get(f"/s/{share['code']}/card.png?v=1")).content == neutral
    assert (await client.get(f"/s/{share['code']}/card.png?v=1&size=square")).content == (
        _render.neutral_image("square")
    )
    for path in (
        f"/showcase/held/{sid.id}/1-og.png",
        f"/s/{share['code']}/held.png",
        f"/api/showcase/held/{sid.id}",
    ):
        assert (await client.get(path)).status_code == 404, path


async def test_purge_deletes_held_images_after_retention_and_records_it(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)
    await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=me.headers)
    row = await share_row(session, share["id"])
    assert row.images_held_at is not None
    leftover = _images.live_key(row.id, 9, "og")
    storage.objects[leftover] = storage.objects[_images.held_key(row.id, 1, "og")]

    now = datetime.now(UTC)
    assert await _images.purge_due(session, storage, 7, now + timedelta(days=6)) == 0
    assert (await share_row(session, row.id)).images_purged_at is None
    assert await _images.purge_due(session, storage, 7, now + timedelta(days=7, minutes=1)) == 1
    row = await share_row(session, row.id)
    assert row.images_purged_at is not None
    assert not [k for k in storage.objects if str(row.id) in k]
    # Done once.
    assert await _images.purge_due(session, storage, 7, now + timedelta(days=30)) == 0


async def test_purge_does_not_record_when_an_object_survives(
    client: AsyncClient,
    session: AsyncSession,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)
    await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=me.headers)

    async def no_delete(key: str) -> None:
        return None

    monkeypatch.setattr(storage, "delete", no_delete)
    later = datetime.now(UTC) + timedelta(days=8)
    assert await _images.purge_due(session, storage, 7, later) == 0
    assert (await share_row(session, share["id"])).images_purged_at is None


async def test_hold_job_retries_a_failed_move(
    client: AsyncClient,
    session: AsyncSession,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)

    async def broken(src: str, dst: str) -> bool:
        raise OSError("storage down")

    monkeypatch.setattr(storage, "copy", broken)
    await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=me.headers)
    row = await share_row(session, share["id"])
    assert row.revoked_at is not None and row.images_held_at is None
    # Neutral at once all the same.
    assert "no longer available" in (await client.get(f"/s/{share['code']}")).text
    monkeypatch.undo()
    # The failure backs off (SEC6C-M1): nothing is tried again before the retry time.
    assert row.hold_attempts == 1 and row.hold_retry_at is not None
    assert await hold(session, storage) == 0
    assert await _images.hold_pending(session, storage, row.hold_retry_at) == 1
    assert (await share_row(session, share["id"])).images_held_at is not None


async def test_rerender_replaces_the_version_and_old_urls_go_neutral(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)
    row = await share_row(session, share["id"])
    row.render_requested_at = datetime.now(UTC)
    from app.modules.identity.models import User

    user = await session.get(User, me.user_id)
    assert user is not None
    user.display_name = "Renamed Person"
    await session.commit()
    # Before the re-render the stored image no longer matches: neutral.
    assert (await client.get(f"/s/{share['code']}/card.png?v=1")).content == (
        _render.neutral_image("og")
    )
    assert await render(session, storage) == 1
    row = await share_row(session, share["id"])
    assert row.card_version == 2 and row.rendered_state is not None
    assert row.rendered_state["name"] == "Renamed Person"
    assert _images.live_key(row.id, 1, "og") not in storage.objects
    assert _images.live_key(row.id, 2, "og") in storage.objects
    assert (await client.get(f"/s/{share['code']}/card.png?v=1")).content == (
        _render.neutral_image("og")
    )
    fresh = await client.get(f"/s/{share['code']}/card.png?v=2")
    assert fresh.content != _render.neutral_image("og")
    assert "card.png?v=2" in (await client.get(f"/s/{share['code']}")).text


async def test_kill_switch_makes_every_page_neutral(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)
    await publish_showcase(session, enabled=False)
    await session.commit()
    assert "no longer available" in (await client.get(f"/s/{share['code']}")).text
    assert (await client.get(f"/s/{share['code']}/card.png?v=1")).content == (
        _render.neutral_image("og")
    )
    # Switching back on restores it (the share itself was never switched off).
    await publish_showcase(session, enabled=True)
    await session.commit()
    assert "no longer available" not in (await client.get(f"/s/{share['code']}")).text


async def test_robots_header_follows_config_and_page_ip_limit(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _live_share(client, session, storage, me)
    await publish_showcase(session, share_page_robots="noindex, nofollow", rate_page_ip="2/60")
    await session.commit()
    first = await client.get(f"/s/{share['code']}")
    assert first.headers["x-robots-tag"] == "noindex, nofollow"
    assert (await client.get(f"/s/{share['code']}")).status_code == 200
    limited = await client.get(f"/s/{share['code']}")
    assert limited.status_code == 429 and "Deed Tester" not in limited.text
    # The image has its own counter.
    assert (await client.get(f"/s/{share['code']}/card.png?v=1")).status_code == 200


async def test_view_count_is_not_counted_for_images_and_is_owner_only(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me, other = await members(session, 2)
    share = await _live_share(client, session, storage, me)
    await client.get(f"/s/{share['code']}")
    await client.get(f"/s/{share['code']}/card.png?v=1")
    assert (await share_row(session, share["id"])).view_count == 1
    page = (await client.get(f"/s/{share['code']}")).text
    assert "view_count" not in page and " views" not in page.lower()
    others = (await client.get("/api/showcase/shares", headers=other.headers)).json()
    assert others["shares"] == []


async def test_items_show_the_most_meaningful_first(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    """PO 2026-11-29: Kindness Hero titles (newest first), deed count, tier, then badges with
    higher milestones first, whatever order the member picked; so the wide card shows the
    title instead of hiding it behind "and N more"."""
    me = await make_member(session)
    witness = await make_member(session)
    await verified_deeds(session, me, witness, 2)
    first = await give_badge(session, me, "first_recognised")
    five = await give_badge(session, me, "kind_5")
    older = await give_title(session, me, month=date(2026, 8, 1))
    newer = await give_title(session, me, month=date(2026, 10, 1))
    await session.commit()
    share = await create(
        client,
        me,
        [
            {"kind": "badge", "id": str(first)},
            {"kind": "tier"},
            {"kind": "badge", "id": str(five)},
            {"kind": "deed_count"},
            {"kind": "title", "id": str(older)},
            {"kind": "title", "id": str(newer)},
        ],
    )
    expected = [
        ("title", "October 2026"),
        ("title", "August 2026"),
        ("deed_count", "2 verified good deeds"),
        ("tier", "Seed tier"),
        ("badge", "5 deeds badge"),
        ("badge", "First recognition badge"),
    ]
    got = [(i["kind"], i["label"]) for i in share["items"]]
    assert [k for k, _ in got] == [k for k, _ in expected]
    assert all(want in label for (_, label), (_, want) in zip(got, expected, strict=True))

    await render(session, storage)
    row = await share_row(session, share["id"])
    assert row.rendered_state is not None
    assert [i["label"] for i in row.rendered_state["items"]] == [label for _, label in got]
    html = (await client.get(f"/s/{share['code']}")).text
    listed = re.findall(r"<li>([^<]*)</li>", html)
    assert listed == [label for _, label in got]
    og = dict(re.findall(r'<meta property="(og:[a-z:]+)" content="([^"]*)">', html))
    assert og["og:description"].startswith("Kindness Hero")
