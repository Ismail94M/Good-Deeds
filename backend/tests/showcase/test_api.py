"""Showcase API S1 to S5 and admin (docs/M6C-DESIGN.md §5, §10 "Unit"): what can be shared,
preview, consent, limits, codes, listing, switching off."""

import base64
import io
import uuid
from datetime import UTC, date, datetime

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditLog
from app.core.events import OutboxEvent
from app.core.storage import MemoryStorage
from app.modules.scoring.models import UserBadge
from app.modules.showcase.models import (
    ItemKind,
    RevokeReason,
    ShowcaseShare,
    ShowcaseShareItem,
)
from tests.deeds.helpers import Member, make_member, members
from tests.fraud.review_helpers import admin
from tests.showcase.helpers import (
    give_badge,
    give_title,
    hold,
    publish_showcase,
    render,
    share_row,
    verified_deeds,
)

pytestmark = pytest.mark.usefixtures("storage")


async def test_options_list_what_is_shareable_now(
    client: AsyncClient, session: AsyncSession
) -> None:
    me, witness = await members(session, 2)
    await verified_deeds(session, me, witness, 2)
    badge = await give_badge(session, me)
    hero = await give_title(session, me)
    top3 = await give_title(session, me, key="top3", place=2, month=date(2026, 9, 1))
    await session.commit()

    resp = await client.get("/api/showcase/options", headers=me.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["enabled"] is True
    assert data["verified_deeds"] == 2
    assert data["verified_deeds_label"] == "2 verified good deeds"
    assert data["tier"]["slug"] == "seed"
    assert data["tier"]["card_label"].endswith(" tier")
    assert [b["id"] for b in data["badges"]] == [str(badge)]
    # Only Kindness Hero titles: "Top 3" is a rank (Q102).
    assert [t["id"] for t in data["titles"]] == [str(hero)]
    assert str(top3) not in resp.text
    assert data["has_avatar"] is False
    assert data["max_active_shares"] == 10 and data["active_shares"] == 0
    # Never points or ranks.
    assert "points" not in resp.text and "rank" not in resp.text


async def test_onboarding_is_required_for_s1_to_s3(
    client: AsyncClient, session: AsyncSession
) -> None:
    fresh = await make_member(session, onboarded=False)
    body = {"items": [{"kind": "tier"}], "consent": True}
    for method, path, payload in (
        ("GET", "/api/showcase/options", None),
        ("POST", "/api/showcase/preview", body),
        ("POST", "/api/showcase/shares", body),
    ):
        resp = await client.request(method, path, json=payload, headers=fresh.headers)
        assert resp.status_code == 403, path
        assert resp.json()["code"] == "onboarding_required"
    # Listing works for any signed-in member.
    assert (await client.get("/api/showcase/shares", headers=fresh.headers)).status_code == 200
    assert (await client.get("/api/showcase/options")).status_code == 401


async def test_preview_returns_a_small_image_and_only_the_terms_on_the_card(
    client: AsyncClient, session: AsyncSession
) -> None:
    me, witness = await members(session, 2)
    await verified_deeds(session, me, witness, 1)
    hero = await give_title(session, me)
    await session.commit()

    resp = await client.post(
        "/api/showcase/preview",
        json={"items": [{"kind": "deed_count"}, {"kind": "title", "id": str(hero)}]},
        headers=me.headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["title"] == "Deed Tester is recognised for kindness on Good Deeds"
    assert data["description"].startswith("Kindness Hero")
    assert data["description"].endswith(" · 1 verified good deed")
    prefix = "data:image/png;base64,"
    assert data["image"].startswith(prefix)
    with Image.open(io.BytesIO(base64.b64decode(data["image"][len(prefix) :]))) as img:
        assert img.size == (600, 314) == (data["image_width"], data["image_height"])
    terms = [e["term"] for e in data["explanations"]]
    assert terms == ["Verified good deeds", "Kindness Hero", "Who verifies"]
    hero_line = data["explanations"][1]["text"]
    assert "completed month" in hero_line
    assert "(at least 3 deeds confirmed by at least 2 different people)" in hero_line
    assert set(data["suggested_texts"]) == {"humble", "grateful", "inviting"}
    assert all("{link}" in t for t in data["suggested_texts"].values())
    # The title comes first whatever order was chosen (PO 2026-11-29).
    assert [i["kind"] for i in data["items"]] == ["title", "deed_count"]


async def test_tier_explanation_names_the_configured_tiers(
    client: AsyncClient, session: AsyncSession
) -> None:
    me = await make_member(session)
    resp = await client.post(
        "/api/showcase/preview", json={"items": [{"kind": "tier"}]}, headers=me.headers
    )
    assert resp.status_code == 200, resp.text
    lines = {e["term"]: e["text"] for e in resp.json()["explanations"]}
    assert set(lines) == {"Tier (Seed, Sprout, Tree, Forest)", "Who verifies"}
    assert "not a rating of the person" in lines["Tier (Seed, Sprout, Tree, Forest)"]


@pytest.mark.parametrize(
    ("items", "code"),
    [
        ([{"kind": "deed_count"}], "item_not_shareable"),  # no verified deeds yet
        ([{"kind": "badge", "id": str(uuid.uuid4())}], "item_not_shareable"),
        ([{"kind": "title", "id": str(uuid.uuid4())}], "item_not_shareable"),
        ([{"kind": "tier"}, {"kind": "tier"}], "duplicate_item"),
    ],
)
async def test_items_that_cannot_be_shared_are_refused(
    client: AsyncClient, session: AsyncSession, items: list[dict[str, str]], code: str
) -> None:
    me = await make_member(session)
    resp = await client.post(
        "/api/showcase/shares", json={"items": items, "consent": True}, headers=me.headers
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == code


async def test_someone_elses_or_a_revoked_award_or_a_rank_title_is_refused(
    client: AsyncClient, session: AsyncSession
) -> None:
    me, other = await members(session, 2)
    theirs = await give_badge(session, other)
    revoked = await give_badge(session, me, "first_recognised")
    top3 = await give_title(session, me, key="top3", place=2)
    row = await session.get(UserBadge, revoked)
    assert row is not None
    row.revoked_at, row.revoked_reason = datetime.now(UTC), "test"
    await session.commit()
    for item in (
        {"kind": "badge", "id": str(theirs)},
        {"kind": "badge", "id": str(revoked)},
        {"kind": "title", "id": str(top3)},
    ):
        resp = await client.post(
            "/api/showcase/shares", json={"items": [item], "consent": True}, headers=me.headers
        )
        assert resp.status_code == 409, item
        assert resp.json()["code"] == "item_not_shareable"


async def test_badge_items_need_an_id_and_unknown_fields_are_refused(
    client: AsyncClient, session: AsyncSession
) -> None:
    me = await make_member(session)
    for body in (
        {"items": [{"kind": "badge"}], "consent": True},
        {"items": [{"kind": "tier", "id": str(uuid.uuid4())}], "consent": True},
        {"items": [{"kind": "rank"}], "consent": True},
        {"items": [], "consent": True},
        {"items": [{"kind": "tier"}], "consent": True, "show_points": True},
    ):
        resp = await client.post("/api/showcase/shares", json=body, headers=me.headers)
        assert resp.status_code == 422, body


async def test_consent_is_required(client: AsyncClient, session: AsyncSession) -> None:
    me = await make_member(session)
    resp = await client.post(
        "/api/showcase/shares",
        json={"items": [{"kind": "tier"}], "consent": False},
        headers=me.headers,
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "consent_required"
    resp = await client.post(
        "/api/showcase/shares", json={"items": [{"kind": "tier"}]}, headers=me.headers
    )
    assert resp.status_code == 422


async def test_create_stores_the_frozen_selection_and_an_unguessable_code(
    client: AsyncClient, session: AsyncSession
) -> None:
    me, witness = await members(session, 2)
    await verified_deeds(session, me, witness, 3)
    badge = await give_badge(session, me)
    await session.commit()
    resp = await client.post(
        "/api/showcase/shares",
        json={
            "items": [{"kind": "badge", "id": str(badge)}, {"kind": "deed_count"}],
            "consent": True,
            "post_text": "Proud of this!",
        },
        headers=me.headers,
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["status"] == "rendering"
    code = data["code"]
    assert len(code) >= 22 and me.handle not in code
    assert data["url"] == f"http://localhost:5173/s/{code}"
    assert data["image_url"] is None
    assert data["linkedin_share_url"] == (
        "https://www.linkedin.com/sharing/share-offsite/?url=http%3A%2F%2Flocalhost%3A5173%2Fs%2F"
        + code
    )
    assert all(data["url"] in t for t in data["suggested_texts"].values())
    assert [e["term"] for e in data["explanations"]] == [
        "Verified good deeds",
        "Badges",
        "Who verifies",
    ]
    share = await share_row(session, data["id"])
    assert share.consent_at is not None and share.render_requested_at is not None
    # SEC6C-L9: post_text is accepted and ignored; nothing of it is stored anywhere.
    assert not hasattr(share, "post_text_hash")
    assert "Proud" not in str([getattr(share, c.key) for c in ShowcaseShare.__table__.columns])
    assert (share.show_name, share.show_avatar, share.show_city, share.show_area) == (
        True,
        False,
        False,
        False,
    )
    assert share.show_profile_link is True
    items = list(
        await session.scalars(
            select(ShowcaseShareItem)
            .where(ShowcaseShareItem.share_id == share.id)
            .order_by(ShowcaseShareItem.position)
        )
    )
    assert [(i.kind, i.ref_id, i.value_at_share) for i in items] == [
        (ItemKind.BADGE, badge, "kind_5"),
        (ItemKind.DEED_COUNT, None, "3"),
    ]
    created = await session.scalar(
        select(OutboxEvent).where(OutboxEvent.event_type == "showcase.share_created")
    )
    assert created is not None and created.payload["share_id"] == str(share.id)
    assert code not in str(created.payload)
    # Two shares never share a code.
    again = await client.post(
        "/api/showcase/shares",
        json={"items": [{"kind": "tier"}], "consent": True},
        headers=me.headers,
    )
    assert again.json()["code"] != code


async def test_max_active_shares_and_daily_rate(client: AsyncClient, session: AsyncSession) -> None:
    me = await make_member(session)
    await publish_showcase(session, max_active_shares=2, rate_create_per_user_day=3)
    await session.commit()
    body = {"items": [{"kind": "tier"}], "consent": True}
    ids = []
    for _ in range(2):
        resp = await client.post("/api/showcase/shares", json=body, headers=me.headers)
        assert resp.status_code == 201
        ids.append(resp.json()["id"])
    resp = await client.post("/api/showcase/shares", json=body, headers=me.headers)
    assert resp.status_code == 409 and resp.json()["code"] == "too_many_shares"
    # Switching one off frees a place, but the daily rate still counts every attempt.
    off = await client.post(f"/api/showcase/shares/{ids[0]}/revoke", headers=me.headers)
    assert off.status_code == 200
    resp = await client.post("/api/showcase/shares", json=body, headers=me.headers)
    assert resp.status_code == 429


async def test_preview_rate_limit(client: AsyncClient, session: AsyncSession) -> None:
    me = await make_member(session)
    await publish_showcase(session, rate_preview_user="2/3600")
    await session.commit()
    body = {"items": [{"kind": "tier"}]}
    for _ in range(2):
        assert (
            await client.post("/api/showcase/preview", json=body, headers=me.headers)
        ).status_code == 200
    assert (
        await client.post("/api/showcase/preview", json=body, headers=me.headers)
    ).status_code == 429


async def test_kill_switch(client: AsyncClient, session: AsyncSession) -> None:
    me = await make_member(session)
    await publish_showcase(session, enabled=False)
    await session.commit()
    items = [{"kind": "tier"}]
    for path, body in (
        ("/api/showcase/preview", {"items": items}),
        ("/api/showcase/shares", {"items": items, "consent": True}),
    ):
        resp = await client.post(path, json=body, headers=me.headers)
        assert resp.status_code == 403 and resp.json()["code"] == "showcase_disabled"
    opts = await client.get("/api/showcase/options", headers=me.headers)
    assert opts.status_code == 200 and opts.json()["enabled"] is False


async def test_avatar_needs_a_live_picture_and_the_config(
    client: AsyncClient, session: AsyncSession
) -> None:
    me = await make_member(session)
    resp = await client.post(
        "/api/showcase/shares",
        json={"items": [{"kind": "tier"}], "consent": True, "show_avatar": True},
        headers=me.headers,
    )
    assert resp.status_code == 409 and resp.json()["code"] == "avatar_not_available"


async def test_list_and_owner_only_view_count_and_revoke(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me, other = await members(session, 2)
    share = await _tier_share(client, me)
    await render(session, storage)
    for _ in range(3):
        assert (await client.get(f"/s/{share['code']}")).status_code == 200

    listed = (await client.get("/api/showcase/shares", headers=me.headers)).json()
    (row,) = listed["shares"]
    assert row["status"] == "live" and row["view_count"] == 3
    assert row["last_viewed_at"] is not None
    assert row["image_url"].endswith(f"/s/{share['code']}/card.png?v=1")
    assert row["square_image_url"].endswith("?v=1&size=square")
    assert (await client.get("/api/showcase/shares", headers=other.headers)).json()["shares"] == []

    # Another member can't switch it off (404, not 403).
    resp = await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=other.headers)
    assert resp.status_code == 404
    resp = await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=me.headers)
    assert resp.status_code == 200
    out = resp.json()
    assert out["status"] == "switched_off" and out["switched_off_by_you"] is True
    assert out["image_url"] is None
    # Idempotent.
    again = await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=me.headers)
    assert again.status_code == 200
    row_db = await share_row(session, share["id"])
    assert row_db.revoked_reason == RevokeReason.MEMBER
    assert row_db.images_held_at is not None


async def test_admin_list_and_audited_revoke(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    boss = await admin(session)
    await session.commit()
    share = await _tier_share(client, me)
    await render(session, storage)

    assert (
        await client.get(f"/api/admin/showcase/shares?user={me.handle}", headers=me.headers)
    ).status_code == 403
    listed = await client.get(f"/api/admin/showcase/shares?user={me.handle}", headers=boss.headers)
    assert listed.status_code == 200
    (row,) = listed.json()["shares"]
    assert row["code"] == share["code"] and row["revoked_reason"] is None

    resp = await client.post(
        f"/api/admin/showcase/shares/{share['id']}/revoke",
        json={"note": "Abuse report confirmed."},
        headers=boss.headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["revoked_reason"] == "admin"
    assert resp.json()["images_held_at"] is not None
    audit = await session.scalar(
        select(AuditLog).where(
            AuditLog.entity_type == "showcase_share", AuditLog.entity_id == share["id"]
        )
    )
    assert audit is not None and audit.actor_id == boss.user_id
    assert audit.reason == "Abuse report confirmed."
    # The owner sees it off, with no reason.
    mine = (await client.get("/api/showcase/shares", headers=me.headers)).json()["shares"][0]
    assert mine["status"] == "switched_off" and mine["switched_off_by_you"] is False
    assert "admin" not in str(mine)


async def test_s5_is_owner_only_even_for_admins(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    """SEC6C-L5: admins switch other members' pages off only through the admin endpoint,
    which needs a note."""
    me = await make_member(session)
    boss = await admin(session)
    await session.commit()
    share = await _tier_share(client, me)
    resp = await client.post(f"/api/showcase/shares/{share['id']}/revoke", headers=boss.headers)
    assert resp.status_code == 404
    assert (await share_row(session, share["id"])).revoked_at is None
    assert await hold(session, storage) == 0


async def _tier_share(client: AsyncClient, member: Member) -> dict[str, str]:
    resp = await client.post(
        "/api/showcase/shares",
        json={"items": [{"kind": "tier"}], "consent": True},
        headers=member.headers,
    )
    assert resp.status_code == 201, resp.text
    data: dict[str, str] = resp.json()
    return data
