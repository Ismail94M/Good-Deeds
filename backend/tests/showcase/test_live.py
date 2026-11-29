"""The live re-check and the event handlers (D127, §6, §9, §10 "Unit", "Events"): items are
lowered or dropped, never raised; a withdrawn award, an inactive account or nothing left
switches a share off; a picture change re-renders."""

import io
import uuid
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import MemoryStorage
from app.modules.deeds import service as deeds
from app.modules.identity.models import User, UserStatus
from app.modules.identity.service import UserAnonymised
from app.modules.media.service import AvatarChanged
from app.modules.scoring.models import HeroTitle, UserBadge
from app.modules.scoring.service import AwardWithdrawn
from app.modules.showcase import _images, _render, _shares
from app.modules.showcase._limits import load_showcase
from app.modules.showcase.models import RevokeReason
from tests.deeds.helpers import Member, make_member, members
from tests.feed.helpers import withdraw_directly
from tests.scoring.board_helpers import counted, reverse, ward
from tests.showcase.helpers import (
    create,
    days_ago,
    give_badge,
    give_title,
    publish_showcase,
    render,
    run_showcase,
    share_row,
    verified_deeds,
)

pytestmark = pytest.mark.usefixtures("storage")


def _red(pixel: object) -> bool:
    assert isinstance(pixel, tuple)
    r, g, b = pixel
    return bool(r > 240 and g < 15 and b < 15)


async def _page(client: AsyncClient, code: str) -> str:
    return (await client.get(f"/s/{code}")).text


async def _status(client: AsyncClient, member: Member, share_id: str) -> str:
    shares = (await client.get("/api/showcase/shares", headers=member.headers)).json()["shares"]
    (row,) = [s for s in shares if s["id"] == share_id]
    status: str = row["status"]
    return status


async def test_deed_count_is_lowered_never_raised(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me, witness = await members(session, 2)
    first, _ = await verified_deeds(session, me, witness, 2)
    await session.commit()
    share = await create(client, me, [{"kind": "deed_count"}, {"kind": "tier"}])
    await render(session, storage)
    assert "2 verified good deeds" in await _page(client, share["code"])

    await withdraw_directly(session, first)
    await session.commit()
    page = await _page(client, share["code"])
    assert "1 verified good deed<" in page and "2 verified" not in page
    assert await _status(client, me, share["id"]) == "changed"
    # The stored image showed 2: it is not served until re-rendered.
    assert (await client.get(f"/s/{share['code']}/card.png?v=1")).content == (
        _render.neutral_image("og")
    )
    assert (await share_row(session, share["id"])).render_requested_at is not None

    await verified_deeds(session, me, witness, 3)  # now 4 live: still at most the 2 shared
    await session.commit()
    page = await _page(client, share["code"])
    assert "2 verified good deeds" in page and "4 verified" not in page


async def test_count_falling_to_zero_switches_a_count_only_share_off(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me, witness = await members(session, 2)
    (only,) = await verified_deeds(session, me, witness, 1)
    await session.commit()
    share = await create(client, me, [{"kind": "deed_count"}])
    await render(session, storage)
    await withdraw_directly(session, only)
    await session.commit()

    # The view is neutral at once but changes nothing (SEC6C-L4) ...
    assert "no longer available" in await _page(client, share["code"])
    assert (await share_row(session, share["id"])).revoked_at is None
    # ... the sweep (or a deed handler) switches it off, and the job holds the images.
    _, config = await load_showcase(session)
    await _shares.recheck_batch(session, config, datetime.now(UTC), None, 1000)
    row = await share_row(session, share["id"])
    assert row.revoked_reason == RevokeReason.NOTHING_VALID
    assert await _images.hold_pending(session, storage, datetime.now(UTC)) >= 1
    assert _images.held_key(row.id, 1, "og") in storage.objects


async def test_count_with_another_item_drops_only_the_count(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me, witness = await members(session, 2)
    (only,) = await verified_deeds(session, me, witness, 1)
    await session.commit()
    share = await create(client, me, [{"kind": "deed_count"}, {"kind": "tier"}])
    await withdraw_directly(session, only)
    await session.commit()
    page = await _page(client, share["code"])
    assert "verified good deed" not in page.split("What this means")[0].split("<ul")[1]
    assert "Seed tier" in page
    assert "<dt>Verified good deeds</dt>" not in page


async def test_tier_is_lowered_never_raised(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me, witness = await members(session, 2)
    region = await ward(session, "TL1")
    deed_id = await counted(
        session, me, witness, region_id=region, verified_at=days_ago(20), points=60
    )
    await session.commit()
    share = await create(client, me, [{"kind": "tier"}])
    assert "Sprout tier" in await _page(client, share["code"])

    await reverse(session, deed_id)
    await session.commit()
    page = await _page(client, share["code"])
    assert "Seed tier" in page and "Sprout tier" not in page

    # Points back up past Tree: the share never shows more than the Sprout it was shared with.
    await counted(session, me, witness, region_id=region, verified_at=days_ago(19), points=300)
    await session.commit()
    page = await _page(client, share["code"])
    assert "Sprout tier" in page and "Tree tier" not in page


async def test_award_withdrawn_switches_off_only_shares_showing_it(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    badge = await give_badge(session, me)
    await session.commit()
    with_badge = await create(client, me, [{"kind": "badge", "id": str(badge)}, {"kind": "tier"}])
    without = await create(client, me, [{"kind": "tier"}])
    await render(session, storage)

    row = await session.get(UserBadge, badge)
    assert row is not None
    row.revoked_at, row.revoked_reason = datetime.now(UTC), "confirmed case"
    await session.flush()
    assert (
        await run_showcase(
            session, AwardWithdrawn(user_id=me.user_id, award="badge", badge_slug="kind_5")
        )
        == 1
    )
    await session.commit()

    off = await share_row(session, with_badge["id"])
    assert off.revoked_reason == RevokeReason.AWARD_WITHDRAWN
    assert (await share_row(session, without["id"])).revoked_at is None
    # The job holds the images (handlers don't touch storage).
    assert off.images_held_at is None
    assert await _images.hold_pending(session, storage, datetime.now(UTC)) == 1
    assert (await share_row(session, with_badge["id"])).images_held_at is not None
    assert "no longer available" in await _page(client, with_badge["code"])
    assert (await client.get(f"/s/{with_badge['code']}/card.png?v=1")).content == (
        _render.neutral_image("og")
    )
    assert "no longer available" not in await _page(client, without["code"])


async def test_a_revoked_title_is_neutral_on_view_before_any_handler(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    title = await give_title(session, me)
    await session.commit()
    share = await create(client, me, [{"kind": "title", "id": str(title)}])
    await render(session, storage)
    assert "Kindness Hero" in await _page(client, share["code"])

    row = await session.get(HeroTitle, title)
    assert row is not None
    row.revoked_at, row.revoked_reason = datetime.now(UTC), "confirmed case"
    await session.commit()
    page = await _page(client, share["code"])
    assert "no longer available" in page and "Kindness Hero" not in page
    assert (await share_row(session, share["id"])).revoked_at is None  # views change nothing
    await run_showcase(
        session,
        AwardWithdrawn(
            user_id=me.user_id,
            award="title",
            period_month=row.period_month,
            level_kind="ward",
            region_id=row.region_id,
            title_key="hero",
        ),
    )
    assert (await share_row(session, share["id"])).revoked_reason == RevokeReason.AWARD_WITHDRAWN


async def test_title_key_no_longer_shareable_is_dropped_not_revoked(
    client: AsyncClient, session: AsyncSession
) -> None:
    me = await make_member(session)
    title = await give_title(session, me)
    await session.commit()
    share = await create(client, me, [{"kind": "title", "id": str(title)}, {"kind": "tier"}])
    await publish_showcase(session, shareable_title_keys=[])
    await session.commit()
    page = await _page(client, share["code"])
    assert "Kindness Hero" not in page and "Seed tier" in page
    assert (await share_row(session, share["id"])).revoked_at is None


async def test_inactive_account_is_neutral_without_switching_off(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    """SEC6C-L4: a suspension makes the page and the image neutral while it lasts; nothing is
    switched off, and the share is live again once the account is active."""
    me = await make_member(session)
    share = await create(client, me, [{"kind": "tier"}])
    await render(session, storage)
    user = await session.get(User, me.user_id)
    assert user is not None
    user.status = UserStatus.SUSPENDED
    await session.commit()
    assert "no longer available" in await _page(client, share["code"])
    assert (await client.get(f"/s/{share['code']}/card.png?v=1")).content == (
        _render.neutral_image("og")
    )
    assert (await share_row(session, share["id"])).revoked_at is None
    user.status = UserStatus.ACTIVE
    await session.commit()
    assert "Seed tier" in await _page(client, share["code"])
    assert (await client.get(f"/s/{share['code']}/card.png?v=1")).content != (
        _render.neutral_image("og")
    )


async def test_sweep_and_renders_leave_an_inactive_account_alone(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    share = await create(client, me, [{"kind": "tier"}])
    user = await session.get(User, me.user_id)
    assert user is not None
    user.status = UserStatus.BLOCKED
    await session.commit()
    _, config = await load_showcase(session)
    checked = await _shares.recheck_batch(session, config, datetime.now(UTC), None, 1000)
    assert uuid.UUID(share["id"]) in checked
    assert await render(session, storage) == 1
    row = await share_row(session, share["id"])
    assert row.revoked_at is None and row.card_version == 0
    # The render waits (no failure counted) until the account is active again.
    assert row.render_attempts == 0 and row.render_retry_at is not None


async def test_account_deletion_switches_every_share_off(
    client: AsyncClient, session: AsyncSession
) -> None:
    me = await make_member(session)
    a = await create(client, me, [{"kind": "tier"}])
    b = await create(client, me, [{"kind": "tier"}], show_name=False)
    assert await run_showcase(session, UserAnonymised(user_id=me.user_id)) == 1
    for share in (a, b):
        assert (await share_row(session, share["id"])).revoked_reason == (
            RevokeReason.ACCOUNT_INACTIVE
        )


async def test_deed_withdrawn_handler_asks_for_a_re_render(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me, witness = await members(session, 2)
    first, _ = await verified_deeds(session, me, witness, 2)
    await session.commit()
    share = await create(client, me, [{"kind": "deed_count"}])
    await render(session, storage)
    assert (await share_row(session, share["id"])).render_requested_at is None
    await withdraw_directly(session, first)
    deed = await deeds.get_deed(session, first)
    assert deed is not None
    await run_showcase(
        session,
        deeds.DeedWithdrawn(
            deed_id=first,
            reporter_id=witness.user_id,
            doer_id=me.user_id,
            previous_status="verified",
            same_act_group_id=deed.same_act_group_id,
        ),
    )
    assert (await share_row(session, share["id"])).render_requested_at is not None
    await session.commit()
    await render(session, storage)
    row = await share_row(session, share["id"])
    assert row.card_version == 2 and row.rendered_state is not None
    assert row.rendered_state["items"][0]["label"] == "1 verified good deed"


async def test_avatar_opt_in_change_and_removal(
    client: AsyncClient,
    session: AsyncSession,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Q101: drawn only when opted in; a new picture re-renders; a removed one falls back to
    initials and the old image is never served meanwhile."""
    me = await make_member(session)
    current: dict[str, str | None] = {"ref": f"{uuid.uuid4()}-1"}
    red = io.BytesIO()
    Image.new("RGB", (512, 512), "#ff0000").save(red, format="WEBP")

    async def ref(session: AsyncSession, user_id: uuid.UUID) -> str | None:
        return current["ref"] if user_id == me.user_id else None

    async def image(
        session: AsyncSession, user_id: uuid.UUID, *, storage: object
    ) -> tuple[str, bytes] | None:
        found = current["ref"]
        return None if found is None else (found, red.getvalue())

    monkeypatch.setattr("app.modules.showcase._selection.live_avatar_ref", ref)
    monkeypatch.setattr("app.modules.showcase._shares.live_avatar_image", image)
    monkeypatch.setattr("app.modules.showcase.router.live_avatar_image", image)

    opts = (await client.get("/api/showcase/options", headers=me.headers)).json()
    assert opts["has_avatar"] is True
    with_photo = await create(client, me, [{"kind": "tier"}], show_avatar=True)
    without = await create(client, me, [{"kind": "tier"}])
    await render(session, storage)
    row = await share_row(session, with_photo["id"])
    assert row.rendered_state is not None and row.rendered_state["avatar_ref"] == current["ref"]
    png = (await client.get(f"/s/{with_photo['code']}/card.png?v=1")).content
    with Image.open(io.BytesIO(png)) as img:
        assert _red(img.convert("RGB").getpixel((88 + 74, 150 + 74)))
    plain = (await client.get(f"/s/{without['code']}/card.png?v=1")).content
    with Image.open(io.BytesIO(plain)) as img:
        assert not _red(img.convert("RGB").getpixel((88 + 20, 150 + 74)))

    # Removed: the event asks only the opted-in share to re-render, and the old image stops.
    current["ref"] = None
    await run_showcase(
        session,
        AvatarChanged(
            user_id=me.user_id,
            avatar_ref=None,
            changed_at=datetime.now(UTC),
            reason="removed_by_owner",
        ),
    )
    await session.commit()
    assert (await share_row(session, with_photo["id"])).render_requested_at is not None
    assert (await share_row(session, without["id"])).render_requested_at is None
    assert (await client.get(f"/s/{with_photo['code']}/card.png?v=1")).content == (
        _render.neutral_image("og")
    )
    await render(session, storage)
    row = await share_row(session, with_photo["id"])
    assert row.card_version == 2 and row.rendered_state is not None
    assert row.rendered_state["avatar_ref"] is None
    png = (await client.get(f"/s/{with_photo['code']}/card.png?v=2")).content
    with Image.open(io.BytesIO(png)) as img:
        assert not _red(img.convert("RGB").getpixel((88 + 74, 150 + 74)))


async def test_allow_avatar_off_hides_the_photo_everywhere(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    me = await make_member(session)

    async def ref(session: AsyncSession, user_id: uuid.UUID) -> str | None:
        return "x-1"

    monkeypatch.setattr("app.modules.showcase._selection.live_avatar_ref", ref)
    share = await create(client, me, [{"kind": "tier"}], show_avatar=True)
    await publish_showcase(session, allow_avatar=False)
    await session.commit()
    _, config = await load_showcase(session)
    row = await share_row(session, share["id"])
    result = await _shares.recheck(session, row, config, datetime.now(UTC))
    assert result.content is not None and result.content.avatar_ref is None
    resp = await client.post(
        "/api/showcase/shares",
        json={"items": [{"kind": "tier"}], "consent": True, "show_avatar": True},
        headers=me.headers,
    )
    assert resp.status_code == 409 and resp.json()["code"] == "avatar_not_available"


async def test_personal_fields_are_shown_only_when_chosen(
    client: AsyncClient, session: AsyncSession
) -> None:
    me = await make_member(session)
    user = await session.get(User, me.user_id)
    assert user is not None
    user.city, user.area = "Bangalore", "Indiranagar"
    await session.commit()
    hidden = await create(client, me, [{"kind": "tier"}], show_name=False, show_profile_link=False)
    page = await _page(client, hidden["code"])
    assert "Deed Tester" not in page and me.handle not in page
    assert "A Good Deeds member" in page
    assert "Bangalore" not in page and "Indiranagar" not in page
    shown = await create(client, me, [{"kind": "tier"}], show_city=True, show_area=True)
    page = await _page(client, shown["code"])
    assert "Indiranagar, Bangalore" in page and f"/u/{me.handle}" in page
