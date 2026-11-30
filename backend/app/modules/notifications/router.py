"""Notifications HTTP routes (docs/M6-DESIGN.md §3.2, N1 to N7), mounted under /api.

Every route needs ``CurrentUser`` and touches the caller's own data only (another person's
notification is 404). Reads (N1, N2, N3, N5) are limited per account by
``notifications.rate_read``, writes (N4, N6, N7) by ``notifications.rate_write``. Routers stay
thin: limit, call the service, commit.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_session
from app.core.ratelimit import Limiter, client_ip
from app.modules.identity.service import CurrentUser
from app.modules.notifications import _sns, service
from app.modules.notifications._limits import NotificationsConfig
from app.modules.notifications.schemas import (
    CategoryOut,
    EmailPreferenceIn,
    EmailPreferences,
    MuteIn,
    NotificationPage,
    PreferenceIn,
    Preferences,
    UnreadCount,
    UnsubscribeResult,
)

router = APIRouter(prefix="/notifications", tags=["notifications"])
Session = Annotated[AsyncSession, Depends(get_session)]


def _now() -> datetime:
    return datetime.now(UTC)


async def _read(session: AsyncSession, limiter: Limiter, user_id: uuid.UUID) -> NotificationsConfig:
    _, config = await service.load_notifications(session)
    await limiter.hit(f"notifications:read:u:{user_id}", config.rate_read)
    return config


async def _write(
    session: AsyncSession, limiter: Limiter, user_id: uuid.UUID
) -> NotificationsConfig:
    _, config = await service.load_notifications(session)
    await limiter.hit(f"notifications:write:u:{user_id}", config.rate_write)
    return config


@router.get("")
async def list_notifications(
    user: CurrentUser,
    session: Session,
    limiter: Limiter,
    cursor: Annotated[str | None, Query(max_length=300)] = None,
    unread: bool = False,
) -> NotificationPage:
    config = await _read(session, limiter, user.id)
    return await service.list_page(
        session,
        viewer_id=user.id,
        viewer_handle=user.handle,
        unread_only=unread,
        cursor=cursor,
        config=config,
    )


@router.get("/unread-count")
async def unread_count(user: CurrentUser, session: Session, limiter: Limiter) -> UnreadCount:
    config = await _read(session, limiter, user.id)
    return await service.unread_count(session, user.id, config)


@router.post("/seen", status_code=204)
async def seen(user: CurrentUser, session: Session, limiter: Limiter) -> Response:
    await _read(session, limiter, user.id)
    await service.mark_seen(session, user.id, _now())
    await session.commit()
    return Response(status_code=204)


@router.post("/read-all", status_code=204)
async def read_all(user: CurrentUser, session: Session, limiter: Limiter) -> Response:
    await _write(session, limiter, user.id)
    await service.mark_all_read(session, user.id, _now())
    await session.commit()
    return Response(status_code=204)


@router.post("/{notification_id}/read", status_code=204)
async def read_one(
    notification_id: uuid.UUID, user: CurrentUser, session: Session, limiter: Limiter
) -> Response:
    await _write(session, limiter, user.id)
    await service.mark_read(session, user.id, notification_id, _now())
    await session.commit()
    return Response(status_code=204)


@router.post("/{notification_id}/unread", status_code=204)
async def unread_one(
    notification_id: uuid.UUID, user: CurrentUser, session: Session, limiter: Limiter
) -> Response:
    await _write(session, limiter, user.id)
    await service.mark_unread(session, user.id, notification_id)
    await session.commit()
    return Response(status_code=204)


@router.get("/preferences")
async def get_preferences(user: CurrentUser, session: Session, limiter: Limiter) -> Preferences:
    config = await _read(session, limiter, user.id)
    return await service.preferences(session, user.id, config)


@router.put("/preferences")
async def put_preference(
    body: PreferenceIn, user: CurrentUser, session: Session, limiter: Limiter
) -> Preferences:
    config = await _write(session, limiter, user.id)
    await service.set_preference(session, user.id, body, config, _now())
    await session.commit()
    return await service.preferences(session, user.id, config)


def _email_prefs(views: list[service.EmailCategoryView]) -> EmailPreferences:
    return EmailPreferences(
        categories=[
            CategoryOut(id=v.id, label=v.label, description=v.description, on=v.on, locked=v.locked)
            for v in views
        ]
    )


@router.get("/email-preferences")
async def get_email_preferences(
    user: CurrentUser, session: Session, limiter: Limiter
) -> EmailPreferences:
    config = await _read(session, limiter, user.id)
    return _email_prefs(await service.email_preferences(session, user.id, config))


@router.put("/email-preferences")
async def put_email_preference(
    body: EmailPreferenceIn, user: CurrentUser, session: Session, limiter: Limiter
) -> EmailPreferences:
    config = await _write(session, limiter, user.id)
    await service.update_email_preference(session, user.id, body.category, body.on, config)
    await session.commit()
    return _email_prefs(await service.email_preferences(session, user.id, config))


_UNSUB_PAGE = (
    "<!doctype html><html><head><meta charset='utf-8'>"
    "<meta name='viewport' content='width=device-width, initial-scale=1'>"
    "<title>Good Deeds email settings</title></head>"
    "<body style='font-family:system-ui;max-width:32rem;margin:3rem auto;padding:0 1rem'>"
    "<h1>Good Deeds</h1><p>{message}</p>"
    "<p>You can change email settings any time in the app, under Settings.</p></body></html>"
)


async def _do_unsubscribe(
    session: AsyncSession, limiter: Limiter, request: Request, token: str
) -> bool:
    _, config = await service.load_notifications(session)
    # Public endpoint: throttle by IP (reuses the write budget).
    await limiter.hit(f"email_unsub:ip:{client_ip(request)}", config.rate_write)
    done = await service.unsubscribe(session, token, config)
    await session.commit()
    return done


@router.post("/email/unsubscribe", response_model=UnsubscribeResult)
async def unsubscribe_one_click(
    request: Request,
    session: Session,
    limiter: Limiter,
    token: Annotated[str, Query(max_length=300)],
) -> UnsubscribeResult:
    """RFC 8058 one-click unsubscribe (no login): the signed token names the user and category."""
    return UnsubscribeResult(unsubscribed=await _do_unsubscribe(session, limiter, request, token))


@router.get("/email/unsubscribe", response_class=HTMLResponse)
async def unsubscribe_page(
    request: Request,
    session: Session,
    limiter: Limiter,
    token: Annotated[str, Query(max_length=300)],
) -> HTMLResponse:
    """A human clicking the unsubscribe link: unsubscribe and show a plain confirmation page."""
    done = await _do_unsubscribe(session, limiter, request, token)
    message = (
        "You've been unsubscribed from these emails."
        if done
        else "This unsubscribe link is invalid or has expired."
    )
    return HTMLResponse(
        _UNSUB_PAGE.format(message=message),
        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"},
    )


@router.post("/email/sns")
async def ses_sns_webhook(request: Request, session: Session, limiter: Limiter) -> Response:
    """SES bounce/complaint notifications via SNS (no login). The message is acted on only when
    its TopicArn matches config and its signature verifies (``_sns``). Always answers 2xx so SNS
    doesn't retry; the body is a short status word."""
    _, config = await service.load_notifications(session)
    await limiter.hit(f"email_sns:ip:{client_ip(request)}", config.rate_write)
    try:
        body = await request.json()
    except ValueError:
        return Response(status_code=400, content="bad_json", media_type="text/plain")
    if not isinstance(body, dict):
        return Response(status_code=400, content="bad_json", media_type="text/plain")
    result = await _sns.handle_message(session, get_settings(), body)
    await session.commit()
    return Response(status_code=200, content=result, media_type="text/plain")


@router.put("/mutes", status_code=204)
async def put_mute(body: MuteIn, user: CurrentUser, session: Session, limiter: Limiter) -> Response:
    config = await _write(session, limiter, user.id)
    await service.mute(session, user.id, body, config, _now())
    await session.commit()
    return Response(status_code=204)


@router.delete("/mutes", status_code=204)
async def delete_mute(
    body: MuteIn, user: CurrentUser, session: Session, limiter: Limiter
) -> Response:
    await _write(session, limiter, user.id)
    await service.unmute(session, user.id, body)
    await session.commit()
    return Response(status_code=204)
