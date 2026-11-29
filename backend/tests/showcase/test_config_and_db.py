"""The ``showcase`` config (D134), the tables' constraints (migration 0035) and the LinkedIn
target in the deed share sheet (D131)."""

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import MemoryStorage
from app.modules.feed.models import FeedShare, ShareTarget
from app.modules.media.service import live_avatar_image, live_avatar_ref
from app.modules.showcase._limits import ShowcaseConfig, load_showcase
from app.modules.showcase.models import ItemKind, ShowcaseShare, ShowcaseShareItem
from tests.deeds.helpers import make_member, members
from tests.feed.helpers import verified_deed


async def test_v1_values(session: AsyncSession) -> None:
    version, config = await load_showcase(session)
    assert version >= 1
    if version == 1:
        assert config.enabled is True
        assert config.max_active_shares == 10
        assert config.share_page_robots == "noindex"
        assert config.allow_avatar is True
        assert config.revoked_image_retention_days == 7
        assert config.shareable_title_keys == ("hero",)
    assert not any("rank" in key for key in ShowcaseConfig.model_fields)


def _values(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "enabled": True,
        "max_active_shares": 10,
        "max_items": 12,
        "rate_create_per_user_day": 20,
        "rate_preview_user": "60/3600",
        "rate_read_user": "120/60",
        "rate_page_ip": "120/60",
        "share_page_robots": "noindex",
        "allow_avatar": True,
        "revoked_image_retention_days": 7,
        "shareable_title_keys": ["hero"],
        "card_cache_seconds": 300,
        "render_max_attempts": 5,
    }
    return base | changes


@pytest.mark.parametrize(
    "changes",
    [
        {"rate_page_ip": "lots"},
        {"share_page_robots": "index"},
        {"max_active_shares": 0},
        {"shareable_title_keys": ["hero", "hero"]},
        {"allow_ranks": True},
        {"card_cache_seconds": 3600},  # SEC6C-L8: at most 5 minutes
        {"render_max_attempts": 0},
    ],
)
def test_bad_config_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ShowcaseConfig.model_validate(_values(**changes))
    ShowcaseConfig.model_validate(_values())


async def _share(session: AsyncSession, **values: Any) -> ShowcaseShare:
    member = await make_member(session, commit=False)
    now = datetime.now(UTC)
    share = ShowcaseShare(
        id=uuid.uuid4(),
        user_id=member.user_id,
        code=uuid.uuid4().hex,
        consent_at=now,
        show_name=True,
        show_avatar=False,
        show_city=False,
        show_area=False,
        show_profile_link=True,
        **values,
    )
    session.add(share)
    return share


@pytest.mark.parametrize(
    "values",
    [
        {"revoked_at": datetime.now(UTC)},  # without a reason
        {"images_held_at": datetime.now(UTC)},  # held while live
        {"card_version": 1},  # a version without its state
        {"rendered_state": {"x": 1}},  # a state without a version
        {"view_count": -1},
    ],
)
async def test_share_constraints(session: AsyncSession, values: dict[str, Any]) -> None:
    await _share(session, **values)
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_item_constraints(session: AsyncSession) -> None:
    share = await _share(session)
    await session.flush()
    session.add(
        ShowcaseShareItem(share_id=share.id, position=0, kind=ItemKind.BADGE, value_at_share="x")
    )
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()

    share = await _share(session)
    await session.flush()
    session.add_all(
        ShowcaseShareItem(share_id=share.id, position=i, kind=ItemKind.TIER, value_at_share="seed")
        for i in range(2)
    )
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()

    share = await _share(session)
    await session.flush()
    with pytest.raises(IntegrityError):
        await session.execute(
            text(
                "INSERT INTO showcase_share_items (share_id, position, kind, value_at_share) "
                "VALUES (:id, 0, 'rank', '1')"
            ),
            {"id": share.id},
        )


async def test_linkedin_is_a_deed_share_target(client: AsyncClient, session: AsyncSession) -> None:
    witness, doer = await members(session, 2)
    deed_id = await verified_deed(session, witness, doer)
    await session.commit()
    resp = await client.post(
        f"/api/feed/deeds/{deed_id}/shares", json={"target": "linkedin"}, headers=witness.headers
    )
    assert resp.status_code == 204, resp.text
    shares = list(await session.scalars(select(FeedShare).where(FeedShare.deed_id == deed_id)))
    assert [s.target for s in shares] == [ShareTarget.LINKEDIN]
    bad = await client.post(
        f"/api/feed/deeds/{deed_id}/shares", json={"target": "myspace"}, headers=witness.headers
    )
    assert bad.status_code == 422


async def test_media_avatar_reads_are_none_without_a_picture(
    session: AsyncSession, storage: MemoryStorage
) -> None:
    member = await make_member(session)
    assert await live_avatar_ref(session, member.user_id) is None
    assert await live_avatar_image(session, member.user_id, storage=storage) is None
