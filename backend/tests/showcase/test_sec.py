"""SEC6C regressions (docs/M6C-SEC.md). Each finding's reproduction (``test_bug_*`` on d66d5eb)
is now a passing regression test with the same intent; the others pin behaviour the review
verified."""

import io
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditLog
from app.core.storage import MemoryStorage
from app.modules.identity.models import User, UserStatus
from app.modules.showcase import _images, _render, _shares, jobs
from app.modules.showcase._content import CardContent, Item
from app.modules.showcase._limits import load_showcase
from app.modules.showcase._shares import new_code
from app.modules.showcase.models import RevokeReason, ShowcaseShare
from tests.deeds.helpers import Member, make_member
from tests.fraud.review_helpers import admin
from tests.showcase.helpers import create, give_title, render, share_row

pytestmark = pytest.mark.usefixtures("storage")


async def _tier_share(client: AsyncClient, me: Member, **flags: Any) -> dict[str, Any]:
    return await create(client, me, [{"kind": "tier"}], **flags)


async def _revoke(client: AsyncClient, me: Member, share_id: str) -> None:
    resp = await client.post(f"/api/showcase/shares/{share_id}/revoke", headers=me.headers)
    assert resp.status_code == 200, resp.text


def _session_factory(session: AsyncSession) -> Any:
    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield session

    return factory


# --------------------------------------------------- SEC6C-M1: hold job spins on failure


async def test_hold_job_stops_when_every_move_keeps_failing(
    client: AsyncClient,
    session: AsyncSession,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC6C-M1: ``hold_pending`` returns how many it *held*, and a failed row backs off, so
    the job returns during a storage outage instead of spinning."""
    me = await make_member(session)
    share = await _tier_share(client, me)
    await render(session, storage)

    async def broken(src: str, dst: str) -> bool:
        raise OSError("storage down")

    monkeypatch.setattr(storage, "copy", broken)
    await _revoke(client, me, share["id"])
    assert (await share_row(session, share["id"])).images_held_at is None

    monkeypatch.setattr(_images, "BATCH", 1)
    monkeypatch.setattr(jobs, "SessionLocal", _session_factory(session))
    monkeypatch.setattr(jobs, "get_storage", lambda: storage)
    real = _images.hold_pending
    calls = 0

    async def counted(s: AsyncSession, st: Any, now: datetime) -> int:
        nonlocal calls
        calls += 1
        if calls > 25:
            raise RuntimeError("hold_revoked is spinning")
        return await real(s, st, now)

    monkeypatch.setattr(_images, "hold_pending", counted)
    await jobs.hold_revoked.func(0)
    assert calls <= 2
    row = await share_row(session, share["id"])
    assert row.images_held_at is None and row.hold_attempts >= 1
    assert row.hold_retry_at is not None


# --------------------------------------------------- SEC6C-L: purge head-of-line starvation


async def test_purge_is_not_starved_by_a_share_that_never_purges(
    client: AsyncClient,
    session: AsyncSession,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    me = await make_member(session)
    a = await _tier_share(client, me)
    b = await _tier_share(client, me, show_name=False)
    await render(session, storage)
    await _revoke(client, me, a["id"])
    await _revoke(client, me, b["id"])
    now = datetime.now(UTC)
    # A was held first, so it is always first in the purge batch.
    await session.execute(
        update(ShowcaseShare)
        .where(ShowcaseShare.id == uuid.UUID(a["id"]))
        .values(images_held_at=now - timedelta(days=9))
    )
    await session.execute(
        update(ShowcaseShare)
        .where(ShowcaseShare.id == uuid.UUID(b["id"]))
        .values(images_held_at=now - timedelta(days=8))
    )
    await session.commit()
    real_delete = storage.delete

    async def stuck_for_a(key: str) -> None:
        if a["id"] in key:
            return None  # an object of A that will not go away
        await real_delete(key)

    monkeypatch.setattr(storage, "delete", stuck_for_a)
    monkeypatch.setattr(_images, "BATCH", 1)
    for _ in range(3):  # three daily runs
        await _images.purge_due(session, storage, 7, now)
    assert (await share_row(session, b["id"])).images_purged_at is not None
    stuck = await share_row(session, a["id"])
    assert stuck.images_purged_at is None and stuck.purge_attempts >= 1  # SEC6C-L2


# --------------------------------------------------- SEC6C-L: render head-of-line blocking


async def test_one_failing_render_does_not_block_every_other_render(
    client: AsyncClient,
    session: AsyncSession,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC6C-L1: a share whose render keeps failing backs off and goes after the others, and is
    switched off (``render_failed``) after ``render_max_attempts``."""
    poison, other = await make_member(session), await make_member(session)
    user = await session.get(User, poison.user_id)
    assert user is not None
    user.display_name = "POISON"
    await session.commit()
    bad = await _tier_share(client, poison)
    good = await _tier_share(client, other)
    real = _render.render_card

    def render_card(content: CardContent, avatar: bytes | None, size: _render.Size) -> bytes:
        if content.name == "POISON":
            raise ValueError("renderer crash")
        return real(content, avatar, size)

    monkeypatch.setattr(_render, "render_card", render_card)
    _, config = await load_showcase(session)
    for _ in range(5):  # batch of 1 stands in for 5 poisoned shares at the head of a batch of 5
        await _shares.render_due(session, storage, config, datetime.now(UTC), 1)
    assert (await share_row(session, bad["id"])).card_version == 0
    assert (await share_row(session, good["id"])).card_version == 1
    # Each retry waits out its backoff; after the last attempt the share is switched off.
    for _ in range(config.render_max_attempts):
        row = await share_row(session, bad["id"])
        if row.revoked_at is not None:
            break
        assert row.render_retry_at is not None
        await _shares.render_due(session, storage, config, row.render_retry_at, 1)
    row = await share_row(session, bad["id"])
    assert row.revoked_reason == RevokeReason.RENDER_FAILED
    assert row.render_attempts == config.render_max_attempts
    assert "no longer available" in (await client.get(f"/s/{bad['code']}")).text


# --------------------------------------------------- SEC6C-L: rendered_state outlives the purge


async def test_purge_scrubs_the_card_text_kept_in_rendered_state(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    user = await session.get(User, me.user_id)
    assert user is not None
    user.city, user.area = "Bangalore", "Koramangala"
    await session.commit()
    share = await _tier_share(client, me, show_city=True, show_area=True)
    await render(session, storage)
    await _revoke(client, me, share["id"])
    later = datetime.now(UTC) + timedelta(days=8)
    assert await _images.purge_due(session, storage, 7, later) == 1
    row = await share_row(session, share["id"])
    assert row.images_purged_at is not None
    state = row.rendered_state or {}
    # Q107: "the originals and every derivative are permanently deleted".
    assert state.get("name") is None and state.get("city") is None and state.get("area") is None
    assert "Koramangala" not in str(state) and me.handle not in str(state)
    assert [i["kind"] for i in state["items"]] == ["tier"]  # the kinds stay, for the owner


# --------------------------------------------------- SEC6C-L: admin S5 skips the note


async def test_admins_cannot_revoke_through_s5_without_a_note(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    boss = await admin(session)
    await session.commit()
    share = await _tier_share(client, me)
    resp = await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=boss.headers)
    audit = await session.scalar(
        select(AuditLog).where(
            AuditLog.entity_type == "showcase_share", AuditLog.entity_id == share["id"]
        )
    )
    # SEC6C-L5: S5 is owner-only; admins use the admin endpoint, which demands a note.
    assert resp.status_code == 404 and audit is None
    assert (await share_row(session, share["id"])).revoked_at is None
    no_note = await client.post(
        f"/api/admin/showcase/shares/{share['id']}/revoke", json={}, headers=boss.headers
    )
    assert no_note.status_code == 422


async def test_admin_share_list_is_audited(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    boss = await admin(session)
    await session.commit()
    await _tier_share(client, me)
    listed = await client.get(f"/api/admin/showcase/shares?user={me.handle}", headers=boss.headers)
    assert listed.status_code == 200
    audit = await session.scalar(select(AuditLog).where(AuditLog.actor_id == boss.user_id))
    assert audit is not None  # SEC6C-L6
    assert audit.action == "showcase_share.listed" and audit.entity_id == str(me.user_id)


# --------------------------------------------------- SEC6C-L: shareability is by key only


async def test_a_hero_key_on_a_non_first_place_is_not_shareable(
    client: AsyncClient, session: AsyncSession
) -> None:
    """SEC6C-L7: shareable titles need a listed key *and* first place, so a config whose
    ``hero`` rule lists more places can never make a rank (Q102) shareable."""
    me = await make_member(session)
    second = await give_title(session, me, key="hero", place=2)
    await session.commit()
    resp = await client.post(
        "/api/showcase/shares",
        json={"items": [{"kind": "title", "id": str(second)}], "consent": True},
        headers=me.headers,
    )
    assert resp.status_code == 409, resp.text
    opts = (await client.get("/api/showcase/options", headers=me.headers)).json()
    assert str(second) not in [t["id"] for t in opts["titles"]]


# --------------------------------------------------- SEC6C-L: suspension is irreversible


async def test_a_lifted_suspension_does_not_destroy_shares(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _tier_share(client, me)
    await render(session, storage)
    user = await session.get(User, me.user_id)
    assert user is not None
    user.status = UserStatus.SUSPENDED
    await session.commit()
    # SEC6C-L4: neutral during the suspension, and an anonymous view changes nothing.
    assert "no longer available" in (await client.get(f"/s/{share['code']}")).text
    assert (await share_row(session, share["id"])).revoked_at is None
    user.status = UserStatus.ACTIVE
    await session.commit()
    assert "no longer available" not in (await client.get(f"/s/{share['code']}")).text


# --------------------------------------------------- verified OK


async def test_unknown_revoked_and_malformed_card_images_are_identical(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _tier_share(client, me)
    await render(session, storage)
    await _revoke(client, me, share["id"])
    answers = [
        await client.get(f"/s/{share['code']}/card.png?v=1"),
        await client.get(f"/s/{new_code()}/card.png?v=1"),
        await client.get("/s/not-a-valid-code!/card.png?v=1"),
    ]
    assert len({a.content for a in answers}) == 1
    assert len({tuple(sorted(a.headers.items())) for a in answers}) == 1


async def test_page_never_carries_ids_avatar_refs_or_the_owner_id(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _tier_share(client, me, show_profile_link=False, show_name=False)
    await render(session, storage)
    html = (await client.get(f"/s/{share['code']}")).text
    for secret in (str(me.user_id), share["id"], me.handle, "avatar", "points", "rank"):
        assert secret not in html, secret


async def test_suspended_owner_gets_a_neutral_card_image_even_at_the_current_version(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await _tier_share(client, me)
    await render(session, storage)
    user = await session.get(User, me.user_id)
    assert user is not None
    user.status = UserStatus.BLOCKED
    await session.commit()
    resp = await client.get(f"/s/{share['code']}/card.png?v=1")
    assert resp.content == _render.neutral_image("og")


def _u(*codes: int) -> str:
    return "".join(map(chr, codes))


NASTY = [
    "Ahmed" + _u(0x0A) + "Khan",  # newline
    _u(0x301, 0x301) + "abc",  # combining marks first
    "Z" + _u(0x301) * 59,  # zalgo
    _u(0x202E) + "evil",  # RTL override
    _u(0x645, 0x62D, 0x645, 0x62F),  # Arabic
    _u(0x1F600, 0x1F468, 0x200D, 0x1F469, 0x200D, 0x1F467),  # emoji, ZWJ sequence
    _u(0x200D, 0x200C, 0xFEFF),  # joiners, BOM
    _u(0xE000, 0xFFFF),  # private use, non-character
    _u(0x1D518, 0x1D52B, 0x20000) * 20,  # astral planes
    "W" * 60,
    "a" + _u(0x915) * 59,
    _u(*range(1, 32)),  # C0 controls
]


@pytest.mark.parametrize("name", NASTY)
def test_renderer_survives_unusual_unicode(name: str) -> None:
    content = CardContent(
        name=name,
        tone=0,
        avatar_ref=None,
        city=name,
        area=name,
        handle="h",
        items=(Item("deed_count", None, "2", "2 verified good deeds"),),
    )
    for size in ("og", "square"):
        with Image.open(io.BytesIO(_render.render_card(content, None, size))) as img:
            assert img.size == _render.SIZES[size]


def test_avatar_decompression_bomb_falls_back_to_initials() -> None:
    bomb = io.BytesIO()
    Image.new("1", (20_000, 20_000)).save(bomb, format="PNG")
    assert _render._avatar_image(bomb.getvalue(), 148) is None
