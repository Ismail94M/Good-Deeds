"""Showcase HTTP routes (docs/M6C-DESIGN.md §5).

``router`` is mounted under ``/api``: S1 to S5 and the admin list/revoke. ``root_router`` is
mounted at the root, not under ``/api``: the public page ``GET /s/{code}`` (S6) and its image
``GET /s/{code}/card.png`` (S7). They are reached through the web origin (Vite's ``^/s/`` proxy
in development, the production proxy later), which forwards the path unchanged, so absolute URLs
use ``GD_WEB_BASE_URL``.

S1 to S3 need ``OnboardedUser``; S4 and S5 any signed-in member (so anyone can still list and
switch off their pages). Routers stay thin: limit, call the service, commit, then move images.
"""

import asyncio
import base64
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.errors import NotFound, TooManyRequests
from app.core.ratelimit import Limiter, client_ip
from app.core.storage import ObjectStorage, get_storage
from app.modules.identity.service import AdminUser, CurrentUser, OnboardedUser
from app.modules.media.service import live_avatar_image
from app.modules.showcase import _images, _page, _render, _selection, _shares
from app.modules.showcase._limits import ShowcaseConfig, load_showcase
from app.modules.showcase.models import RevokeReason, ShowcaseShare
from app.modules.showcase.schemas import (
    AdminRevokeIn,
    AdminShareList,
    AdminShareOut,
    CardItemOut,
    OptionsOut,
    PreviewOut,
    Selection,
    ShareCreate,
    ShareCreated,
    ShareList,
    ShareOut,
)

router = APIRouter(tags=["showcase"])
root_router = APIRouter(tags=["showcase"], include_in_schema=False)
Session = Annotated[AsyncSession, Depends(get_session)]
Storage = Annotated[ObjectStorage, Depends(get_storage)]


def _now() -> datetime:
    return datetime.now(UTC)


async def _config(session: AsyncSession) -> ShowcaseConfig:
    _, config = await load_showcase(session)
    return config


async def _read(session: AsyncSession, limiter: Limiter, user_id: uuid.UUID) -> ShowcaseConfig:
    config = await _config(session)
    await limiter.hit(f"showcase:read:u:{user_id}", config.rate_read_user)
    return config


async def _hold(session: AsyncSession, storage: ObjectStorage, share_id: uuid.UUID | None) -> None:
    if share_id is not None:
        await _images.hold_one(session, storage, share_id, _now())


# --------------------------------------------------- S1 options


@router.get("/showcase/options", response_model=OptionsOut)
async def options(user: OnboardedUser, session: Session, limiter: Limiter) -> OptionsOut:
    config = await _read(session, limiter, user.id)
    return await _selection.options(
        session, user.id, config, await _shares.active_count(session, user.id)
    )


# --------------------------------------------------- S2 preview


@router.post("/showcase/preview", response_model=PreviewOut)
async def preview(
    body: Selection, user: OnboardedUser, session: Session, limiter: Limiter, storage: Storage
) -> PreviewOut:
    config = await _config(session)
    if not config.enabled:
        raise _shares.disabled()
    await limiter.hit(f"showcase:preview:u:{user.id}", config.rate_preview_user)
    frozen, flags = await _selection.freeze(session, user.id, body, config)
    result = await _selection.live(session, user.id, frozen, flags, config)
    if result.content is None:
        raise _selection.not_shareable()
    content = result.content
    avatar = None
    if content.avatar_ref is not None:
        found = await live_avatar_image(session, user.id, storage=storage)
        avatar = found[1] if found is not None else None
    png = await asyncio.to_thread(_render.render_preview, content, avatar)
    width = _render.PREVIEW_WIDTH
    og_w, og_h = _render.SIZES["og"]
    return PreviewOut(
        title=_selection.og_title(content),
        description=_selection.og_description(content),
        image="data:image/png;base64," + base64.b64encode(png).decode(),
        image_width=width,
        image_height=round(og_h * width / og_w),
        items=[CardItemOut(kind=i.kind, label=i.label) for i in content.items],
        explanations=await _selection.explain(session, user.id, content),
        suggested_texts=_selection.suggested_texts(None),
    )


# --------------------------------------------------- S3 create, S4 list, S5 revoke


@router.post("/showcase/shares", response_model=ShareCreated, status_code=201)
async def create_share(
    body: ShareCreate, user: OnboardedUser, session: Session, limiter: Limiter
) -> ShareCreated:
    config = await _config(session)
    if not config.enabled:
        raise _shares.disabled()
    await limiter.hit(f"showcase:create:u:{user.id}", config.create_rate)
    now = _now()
    share = await _shares.create(session, user.id, body, config, now)
    await session.commit()
    out = await _shares.share_out(session, share, config, now)
    await session.commit()
    result = await _selection.live(
        session,
        user.id,
        await _shares.frozen_of(session, share.id),
        _shares.flags_of(share),
        config,
    )
    explanations = (
        await _selection.explain(session, user.id, result.content)
        if result.content is not None
        else []
    )
    return ShareCreated(
        **out.model_dump(),
        explanations=explanations,
        suggested_texts=_selection.suggested_texts(out.url),
        linkedin_share_url=_shares.linkedin_url(out.url),
    )


@router.get("/showcase/shares", response_model=ShareList)
async def list_shares(
    user: CurrentUser, session: Session, limiter: Limiter, storage: Storage
) -> ShareList:
    config = await _read(session, limiter, user.id)
    now = _now()
    shares = [
        await _shares.share_out(session, s, config, now)
        for s in await _shares.list_own(session, user.id)
    ]
    await session.commit()
    # A re-check above may have switched some off: hold their images now (the job also would).
    await _images.hold_pending(session, storage, now)
    return ShareList(shares=shares, max_active_shares=config.max_active_shares)


@router.post("/showcase/shares/{share_id}/revoke", response_model=ShareOut)
async def revoke_share(
    share_id: uuid.UUID, user: CurrentUser, session: Session, limiter: Limiter, storage: Storage
) -> ShareOut:
    """S5: the owner switches a share off; an admin may too (audited, reason ``admin``)."""
    config = await _read(session, limiter, user.id)
    now = _now()
    if user.role == "admin":
        share = await session.get(ShowcaseShare, share_id)
        if share is None:
            raise NotFound("We couldn't find that shared page.", code="share_not_found")
        if share.user_id != user.id:
            await _shares.revoke(
                session, share_id, RevokeReason.ADMIN, now, admin_id=user.id, note="S5"
            )
            await session.commit()
            await _hold(session, storage, share_id)
            share = await _shares.owned(session, share_id, share.user_id)
            return await _shares.share_out(session, share, config, now)
    await _shares.owned(session, share_id, user.id)
    await _shares.revoke(session, share_id, RevokeReason.MEMBER, now)
    await session.commit()
    await _hold(session, storage, share_id)
    share = await _shares.owned(session, share_id, user.id)
    return await _shares.share_out(session, share, config, now)


# --------------------------------------------------- admin


def _admin_out(handle: str, share: ShowcaseShare) -> AdminShareOut:
    state = share.rendered_state or {}
    return AdminShareOut(
        id=share.id,
        code=share.code,
        url=_shares.share_url(share.code),
        user_handle=handle,
        created_at=share.created_at,
        revoked_at=share.revoked_at,
        revoked_reason=share.revoked_reason.value if share.revoked_reason else None,
        items=[CardItemOut(kind=i["kind"], label=i["label"]) for i in state.get("items") or []],
        view_count=share.view_count,
        images_held_at=share.images_held_at,
        images_purged_at=share.images_purged_at,
    )


@router.get("/admin/showcase/shares", response_model=AdminShareList, tags=["admin"])
async def admin_list(
    admin: AdminUser, session: Session, user: Annotated[str, Query(min_length=1, max_length=40)]
) -> AdminShareList:
    handle, shares = await _shares.admin_list(session, user)
    return AdminShareList(shares=[_admin_out(handle, s) for s in shares])


@router.post(
    "/admin/showcase/shares/{share_id}/revoke", response_model=AdminShareOut, tags=["admin"]
)
async def admin_revoke(
    share_id: uuid.UUID, body: AdminRevokeIn, admin: AdminUser, session: Session, storage: Storage
) -> AdminShareOut:
    share = await session.get(ShowcaseShare, share_id)
    if share is None:
        raise NotFound("We couldn't find that shared page.", code="share_not_found")
    await _shares.revoke(
        session, share_id, RevokeReason.ADMIN, _now(), admin_id=admin.id, note=body.note
    )
    await session.commit()
    await _hold(session, storage, share_id)
    share = await session.get(ShowcaseShare, share_id, populate_existing=True)
    assert share is not None
    handle = await _shares.owner_handle(session, share.user_id)
    return _admin_out(handle, share)


# --------------------------------------------------- S6, S7 public (root, not /api)


def _too_many_html(robots: str) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><title>Good Deeds</title><p>Too many requests. Please try again soon.</p>",
        status_code=429,
        headers=_page.headers(robots),
    )


@root_router.get("/s/{code}", response_class=HTMLResponse)
async def share_page(
    code: str, request: Request, session: Session, limiter: Limiter, storage: Storage
) -> HTMLResponse:
    config = await _config(session)
    headers = _page.headers(config.share_page_robots)
    try:
        await limiter.hit(f"showcase:page:ip:{client_ip(request)}", config.rate_page_ip)
    except TooManyRequests:
        return _too_many_html(config.share_page_robots)
    now = _now()
    view, revoked = await _shares.public_view(session, code, config, now, count_view=True)
    await _hold(session, storage, revoked)
    base = _shares.base_url()
    if view is None:
        safe_code = code if _shares.valid_code(code) else ""
        html = _page.neutral_page(base_url=base, code=safe_code, robots=config.share_page_robots)
        return HTMLResponse(html, headers=headers)
    html = _page.share_page(
        base_url=base,
        code=view.share.code,
        card_version=view.share.card_version,
        content=view.content,
        explanations=await _selection.explain(session, view.share.user_id, view.content),
        robots=config.share_page_robots,
    )
    return HTMLResponse(html, headers=headers)


NEUTRAL_CACHE_SECONDS = 300


@root_router.get("/s/{code}/card.png")
async def card_png(
    code: str,
    request: Request,
    session: Session,
    limiter: Limiter,
    storage: Storage,
    v: Annotated[int | None, Query(ge=0, le=1_000_000)] = None,
    size: Literal["og", "square"] = "og",
) -> Response:
    config = await _config(session)
    try:
        await limiter.hit(f"showcase:card:ip:{client_ip(request)}", config.rate_page_ip)
    except TooManyRequests:
        return Response(status_code=429, headers={"Cache-Control": "no-store"})
    data, revoked = await _shares.card_image(session, storage, code, v, size, config, _now())
    await _hold(session, storage, revoked)
    common = {"X-Content-Type-Options": "nosniff", "X-Robots-Tag": config.share_page_robots}
    if data is None:
        return Response(
            _render.neutral_image(size),
            media_type="image/png",
            headers={**common, "Cache-Control": f"public, max-age={NEUTRAL_CACHE_SECONDS}"},
        )
    return Response(
        data,
        media_type="image/png",
        headers={**common, "Cache-Control": f"public, max-age={config.card_cache_seconds}"},
    )
