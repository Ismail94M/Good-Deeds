"""Shares: create, list, revoke, re-check, render, and the public reads (§5, D127, D130, D135).

Lock order: the per-member ``showcase_user`` advisory lock (create only), then share rows by id.
A revoke always sets ``revoked_at`` in the database first; the image move follows after commit
(``_images.hold_one``), and S6/S7 are neutral from the moment ``revoked_at`` is set.
"""

import re
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from urllib.parse import quote

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.config import get_settings
from app.core.db import advisory_xact_lock
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.core.events import emit
from app.core.security import keyed_hash
from app.core.storage import ObjectStorage
from app.modules.identity import service as identity
from app.modules.media.service import live_avatar_image
from app.modules.showcase import _images, _render
from app.modules.showcase._content import CardContent
from app.modules.showcase._limits import ShowcaseConfig
from app.modules.showcase._selection import Flags, Frozen, Live, freeze, live
from app.modules.showcase.events import ShowcaseShareCreated, ShowcaseShareRevoked
from app.modules.showcase.models import ItemKind, RevokeReason, ShowcaseShare, ShowcaseShareItem
from app.modules.showcase.schemas import CardItemOut, ShareCreate, ShareOut

# D130: 18 random bytes, URL-safe (24 characters).
CODE_BYTES = 18
CODE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
LIST_LIMIT = 50
GENERIC_LABELS = {
    ItemKind.DEED_COUNT: "Verified good deeds",
    ItemKind.TIER: "Tier",
    ItemKind.BADGE: "Badge",
    ItemKind.TITLE: "Kindness Hero title",
}


def new_code() -> str:
    return secrets.token_urlsafe(CODE_BYTES)


def valid_code(code: str) -> bool:
    return CODE_PATTERN.match(code) is not None


def base_url() -> str:
    return get_settings().web_base_url.rstrip("/")


def share_url(code: str) -> str:
    return f"{base_url()}/s/{code}"


def image_url(code: str, version: int, size: _render.Size = "og") -> str:
    suffix = "" if size == "og" else "&size=square"
    return f"{base_url()}/s/{code}/card.png?v={version}{suffix}"


def linkedin_url(url: str) -> str:
    """L1: LinkedIn's own share composer with our URL (url only; text can't be pre-filled)."""
    return "https://www.linkedin.com/sharing/share-offsite/?url=" + quote(url, safe="")


def disabled() -> AppError:
    return Forbidden("Sharing achievements is switched off for now.", code="showcase_disabled")


def flags_of(share: ShowcaseShare) -> Flags:
    return Flags(
        show_name=share.show_name,
        show_avatar=share.show_avatar,
        show_city=share.show_city,
        show_area=share.show_area,
        show_profile_link=share.show_profile_link,
    )


async def frozen_of(session: AsyncSession, share_id: uuid.UUID) -> list[Frozen]:
    rows = await session.scalars(
        select(ShowcaseShareItem)
        .where(ShowcaseShareItem.share_id == share_id)
        .order_by(ShowcaseShareItem.position)
    )
    return [Frozen(r.kind, r.ref_id, r.value_at_share) for r in rows]


async def active_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    count = await session.scalar(
        select(func.count())
        .select_from(ShowcaseShare)
        .where(ShowcaseShare.user_id == user_id, ShowcaseShare.revoked_at.is_(None))
    )
    return int(count or 0)


# --------------------------------------------------- S3 create


async def create(
    session: AsyncSession,
    user_id: uuid.UUID,
    body: ShareCreate,
    config: ShowcaseConfig,
    now: datetime,
) -> ShowcaseShare:
    """Create a share and queue its render. The caller commits."""
    if not config.enabled:
        raise disabled()
    if body.consent is not True:
        raise AppError(
            "Please confirm that you understand this page will be public.",
            code="consent_required",
        )
    await advisory_xact_lock(session, "showcase_user", str(user_id))
    if await active_count(session, user_id) >= config.max_active_shares:
        raise Conflict(
            f"You can have up to {config.max_active_shares} shared pages. Switch one off first.",
            code="too_many_shares",
        )
    frozen, flags = await freeze(session, user_id, body, config)
    share = ShowcaseShare(
        id=uuid.uuid4(),
        user_id=user_id,
        code=new_code(),
        created_at=now,
        consent_at=now,
        show_name=flags.show_name,
        show_avatar=flags.show_avatar,
        show_city=flags.show_city,
        show_area=flags.show_area,
        show_profile_link=flags.show_profile_link,
        post_text_hash=keyed_hash("showcase_post", body.post_text) if body.post_text else None,
        card_version=0,
        render_requested_at=now,
        view_count=0,
    )
    session.add(share)
    await session.flush()
    session.add_all(
        ShowcaseShareItem(
            share_id=share.id, position=i, kind=f.kind, ref_id=f.ref_id, value_at_share=f.value
        )
        for i, f in enumerate(frozen)
    )
    emit(
        session,
        ShowcaseShareCreated(
            share_id=share.id,
            user_id=user_id,
            item_kinds=[f.kind.value for f in frozen],
            show_avatar=flags.show_avatar,
        ),
    )
    await session.flush()
    return share


# --------------------------------------------------- revoke and re-check


async def _lock(session: AsyncSession, share_id: uuid.UUID) -> ShowcaseShare | None:
    return await session.scalar(
        select(ShowcaseShare)
        .where(ShowcaseShare.id == share_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _apply_revoke(
    session: AsyncSession,
    share: ShowcaseShare,
    reason: RevokeReason,
    now: datetime,
    *,
    admin_id: uuid.UUID | None = None,
    note: str | None = None,
) -> None:
    share.revoked_at = now
    share.revoked_reason = reason
    share.revoked_by = admin_id
    share.render_requested_at = None
    if admin_id is not None:
        record_audit(
            session,
            entity_type="showcase_share",
            entity_id=str(share.id),
            action="showcase_share.revoked",
            actor_id=admin_id,
            old_value={"revoked": False},
            new_value={"revoked": True, "reason": reason.value, "user_id": str(share.user_id)},
            reason=note,
        )
    emit(
        session,
        ShowcaseShareRevoked(share_id=share.id, user_id=share.user_id, reason=reason.value),
    )


async def revoke(
    session: AsyncSession,
    share_id: uuid.UUID,
    reason: RevokeReason,
    now: datetime,
    *,
    admin_id: uuid.UUID | None = None,
    note: str | None = None,
) -> bool:
    """Switch a share off (locks the row). False if it was already off. The caller commits and
    then runs ``_images.hold_one``."""
    share = await _lock(session, share_id)
    if share is None or share.revoked_at is not None:
        return False
    _apply_revoke(session, share, reason, now, admin_id=admin_id, note=note)
    await session.flush()
    return True


async def recheck(
    session: AsyncSession, share: ShowcaseShare, config: ShowcaseConfig, now: datetime
) -> Live:
    """D127 for one live share: switch it off when it must be, or ask for a render when the
    stored images no longer show exactly the live state. The caller commits."""
    result = await live(
        session, share.user_id, await frozen_of(session, share.id), flags_of(share), config
    )
    if result.revoke is not None:
        await revoke(session, share.id, result.revoke, now)
        return result
    assert result.content is not None
    if share.rendered_state != result.content.to_json():
        await session.execute(
            update(ShowcaseShare)
            .where(
                ShowcaseShare.id == share.id,
                ShowcaseShare.revoked_at.is_(None),
                ShowcaseShare.render_requested_at.is_(None),
            )
            .values(render_requested_at=now)
            .execution_options(synchronize_session=False)
        )
    return result


async def recheck_user(
    session: AsyncSession, user_id: uuid.UUID, config: ShowcaseConfig, now: datetime
) -> int:
    """Re-check every live share of a member (handlers). Returns how many were switched off."""
    ids = list(
        await session.scalars(
            select(ShowcaseShare.id)
            .where(ShowcaseShare.user_id == user_id, ShowcaseShare.revoked_at.is_(None))
            .order_by(ShowcaseShare.id)
        )
    )
    off = 0
    for share_id in ids:
        share = await _lock(session, share_id)
        if share is None or share.revoked_at is not None:
            continue
        if (await recheck(session, share, config, now)).revoke is not None:
            off += 1
    return off


async def revoke_all(
    session: AsyncSession, user_id: uuid.UUID, reason: RevokeReason, now: datetime
) -> int:
    ids = list(
        await session.scalars(
            select(ShowcaseShare.id)
            .where(ShowcaseShare.user_id == user_id, ShowcaseShare.revoked_at.is_(None))
            .order_by(ShowcaseShare.id)
        )
    )
    return sum([await revoke(session, share_id, reason, now) for share_id in ids])


async def request_render(
    session: AsyncSession, user_id: uuid.UUID, now: datetime, *, avatar_only: bool
) -> int:
    """Ask for a re-render of the member's live shares (all, or only those showing the photo)."""
    stmt = (
        update(ShowcaseShare)
        .where(ShowcaseShare.user_id == user_id, ShowcaseShare.revoked_at.is_(None))
        .values(render_requested_at=now)
        .execution_options(synchronize_session=False)
    )
    if avatar_only:
        stmt = stmt.where(ShowcaseShare.show_avatar.is_(True))
    result = await session.execute(stmt)
    return int(getattr(result, "rowcount", 0) or 0)


# --------------------------------------------------- the render job


async def render_one(
    session: AsyncSession,
    storage: ObjectStorage,
    share_id: uuid.UUID,
    config: ShowcaseConfig,
    now: datetime,
) -> bool:
    """Render one due share (row locked). Commits. True when it is done (rendered, switched off
    or not due any more)."""
    share = await _lock(session, share_id)
    if share is None or share.revoked_at is not None or share.render_requested_at is None:
        await session.commit()
        return True
    result = await recheck(session, share, config, now)
    if result.content is None:
        await session.commit()
        return True
    content = result.content
    avatar: bytes | None = None
    if content.avatar_ref is not None:
        found = await live_avatar_image(session, share.user_id, storage=storage)
        if found is None or found[0] != content.avatar_ref:
            # The picture changed meanwhile: draw initials now; the next re-check asks again.
            content = replace(content, avatar_ref=None)
        else:
            avatar = found[1]
    previous = share.card_version
    version = previous + 1
    try:
        await _images.upload(storage, share.id, version, content, avatar)
    except Exception:
        await session.commit()  # nothing changed yet; releases the row lock
        return False
    share.card_version = version
    share.rendered_state = content.to_json()
    share.render_requested_at = None
    await session.commit()
    if previous:
        await _images.delete_version(storage, share_id, previous)
    return True


async def render_due(
    session: AsyncSession, storage: ObjectStorage, config: ShowcaseConfig, now: datetime, batch: int
) -> int:
    """One batch of due renders, oldest request first. Returns how many were attempted."""
    ids = list(
        await session.scalars(
            select(ShowcaseShare.id)
            .where(
                ShowcaseShare.revoked_at.is_(None),
                ShowcaseShare.render_requested_at.is_not(None),
            )
            .order_by(ShowcaseShare.render_requested_at)
            .limit(batch)
        )
    )
    await session.commit()
    for share_id in ids:
        await render_one(session, storage, share_id, config, now)
    return len(ids)


async def recheck_batch(
    session: AsyncSession,
    config: ShowcaseConfig,
    now: datetime,
    after: uuid.UUID | None,
    batch: int,
) -> list[uuid.UUID]:
    """The hourly sweep: re-check a page of live shares (catches account status changes, which
    have no event, and counts or tiers that fell). Commits. Returns the ids checked."""
    stmt = select(ShowcaseShare.id).where(ShowcaseShare.revoked_at.is_(None))
    if after is not None:
        stmt = stmt.where(ShowcaseShare.id > after)
    ids = list(await session.scalars(stmt.order_by(ShowcaseShare.id).limit(batch)))
    for share_id in ids:
        share = await _lock(session, share_id)
        if share is not None and share.revoked_at is None:
            await recheck(session, share, config, now)
        await session.commit()
    return ids


# --------------------------------------------------- S6, S7 public reads


@dataclass(frozen=True)
class PublicView:
    share: ShowcaseShare
    content: CardContent


async def _by_code(session: AsyncSession, code: str) -> ShowcaseShare | None:
    if not valid_code(code):
        return None
    return await session.scalar(select(ShowcaseShare).where(ShowcaseShare.code == code))


async def public_view(
    session: AsyncSession, code: str, config: ShowcaseConfig, now: datetime, *, count_view: bool
) -> tuple[PublicView | None, uuid.UUID | None]:
    """The live content of a share, or None for the neutral page. Also returns the id of a share
    this view just switched off (the caller holds its images after commit). Commits."""
    if not config.enabled:
        return None, None
    share = await _by_code(session, code)
    if share is None or share.revoked_at is not None:
        await session.commit()
        return None, None
    result = await recheck(session, share, config, now)
    if result.content is None:
        await session.commit()
        return None, share.id
    if count_view:
        await session.execute(
            update(ShowcaseShare)
            .where(ShowcaseShare.id == share.id)
            .values(view_count=ShowcaseShare.view_count + 1, last_viewed_at=now)
            .execution_options(synchronize_session=False)
        )
    await session.commit()
    return PublicView(share, result.content), None


async def card_image(
    session: AsyncSession,
    storage: ObjectStorage,
    code: str,
    version: int | None,
    size: _render.Size,
    config: ShowcaseConfig,
    now: datetime,
) -> tuple[bytes | None, uuid.UUID | None]:
    """S7: the stored card bytes when the URL's version is the current one and the images still
    show the live state; else None (neutral). Also the id of a share just switched off."""
    view, revoked = await public_view(session, code, config, now, count_view=False)
    if view is None or version is None or version < 1:
        return None, revoked
    share = view.share
    if version != share.card_version or share.rendered_state != view.content.to_json():
        return None, None
    return await _images.read_live(storage, share.id, version, size), None


# --------------------------------------------------- S4, S5, admin


async def owned(session: AsyncSession, share_id: uuid.UUID, user_id: uuid.UUID) -> ShowcaseShare:
    share = await session.get(ShowcaseShare, share_id, populate_existing=True)
    if share is None or share.user_id != user_id:
        raise NotFound("We couldn't find that shared page.", code="share_not_found")
    return share


def _stored_items(share: ShowcaseShare, frozen: Sequence[Frozen]) -> list[CardItemOut]:
    """Labels of a switched-off share: as last drawn, or generic ones (never re-read live)."""
    state = share.rendered_state or {}
    drawn = state.get("items") or []
    if drawn:
        return [CardItemOut(kind=i["kind"], label=i["label"]) for i in drawn]
    return [CardItemOut(kind=f.kind.value, label=GENERIC_LABELS[f.kind]) for f in frozen]


async def share_out(
    session: AsyncSession, share: ShowcaseShare, config: ShowcaseConfig, now: datetime
) -> ShareOut:
    """The owner's view of a share, re-checked live when it is on (may switch it off)."""
    content: CardContent | None = None
    changed = False
    if share.revoked_at is None:
        locked = await _lock(session, share.id)
        assert locked is not None
        result = await recheck(session, locked, config, now)
        share = locked
        content, changed = result.content, result.changed
    frozen = await frozen_of(session, share.id)
    if share.revoked_at is not None or content is None:
        status = "switched_off"
        items = _stored_items(share, frozen)
    else:
        status = "changed" if changed else ("rendering" if share.card_version == 0 else "live")
        items = [CardItemOut(kind=i.kind, label=i.label) for i in content.items]
    shows_images = share.revoked_at is None and share.card_version > 0
    return ShareOut(
        id=share.id,
        code=share.code,
        url=share_url(share.code),
        status=status,
        created_at=share.created_at,
        revoked_at=share.revoked_at,
        switched_off_by_you=share.revoked_reason == RevokeReason.MEMBER,
        items=items,
        show_name=share.show_name,
        show_avatar=share.show_avatar,
        show_city=share.show_city,
        show_area=share.show_area,
        show_profile_link=share.show_profile_link,
        view_count=share.view_count,
        last_viewed_at=share.last_viewed_at,
        image_url=image_url(share.code, share.card_version) if shows_images else None,
        square_image_url=(
            image_url(share.code, share.card_version, "square") if shows_images else None
        ),
    )


async def list_own(session: AsyncSession, user_id: uuid.UUID) -> list[ShowcaseShare]:
    return list(
        await session.scalars(
            select(ShowcaseShare)
            .where(ShowcaseShare.user_id == user_id)
            .order_by(ShowcaseShare.created_at.desc(), ShowcaseShare.id)
            .limit(LIST_LIMIT)
        )
    )


async def admin_list(session: AsyncSession, handle: str) -> tuple[str, list[ShowcaseShare]]:
    user = await identity.get_user_by_handle(session, handle)
    if user is None:
        raise NotFound("We couldn't find that person.", code="user_not_found")
    rows = await session.scalars(
        select(ShowcaseShare)
        .where(ShowcaseShare.user_id == user.id)
        .order_by(ShowcaseShare.created_at.desc(), ShowcaseShare.id)
        .limit(200)
    )
    return user.handle, list(rows)


async def owner_handle(session: AsyncSession, user_id: uuid.UUID) -> str:
    user = await identity.get_user(session, user_id)
    return user.handle if user is not None else ""
