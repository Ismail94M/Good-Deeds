"""Card image objects and their lifecycle (D129, D135, Q107).

- Live images: ``showcase/live/{share_id}/{card_version}-{og|square}.png``, served only through
  S7 for the share's current ``card_version`` and only while the stored ``rendered_state``
  matches the live re-check.
- On any revoke the images move at once to ``showcase/held/{share_id}/...``, which has no public
  route: ``hold_pending`` runs right after a revoking request commits, and the
  ``showcase.hold_revoked`` job retries anything left every 10 seconds. S6/S7 are neutral from
  the moment ``revoked_at`` is set, whatever the objects' state.
- ``purge_due`` deletes held images ``revoked_image_retention_days`` after the hold, checks
  with a HEAD request that every one is gone and only then sets ``images_purged_at`` and scrubs
  the card text kept in ``rendered_state`` (SEC6C-L3).
- Failing holds and purges back off per share (``*_attempts``, ``*_retry_at``; SEC6C-M1, L2),
  so a storage outage can't make a job spin and a stuck share can't block the ones after it.
- A re-render writes the next version and deletes the superseded one at once (it belongs to a
  share that is still live; old ``card_version`` URLs already get the neutral image).
"""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import ObjectStorage, move
from app.modules.showcase import _render
from app.modules.showcase._content import CardContent
from app.modules.showcase.models import ItemKind, ShowcaseShare

log = logging.getLogger(__name__)

PREFIX = "showcase/"
LIVE = "showcase/live/"
HELD = "showcase/held/"
CONTENT_TYPE = "image/png"
# Objects are private; S7 sets the public caching headers.
CACHE_CONTROL = "private, max-age=3600"
NAMES: tuple[_render.Size, ...] = ("og", "square")
MAX_IMAGE_BYTES = 5 * 1024 * 1024
BATCH = 20
# Backoff after a failed attempt: 30 s, 1 min, 2 min, ... capped at 1 hour.
BACKOFF_FIRST = timedelta(seconds=30)
BACKOFF_MAX = timedelta(hours=1)
GENERIC_LABELS = {
    ItemKind.DEED_COUNT.value: "Verified good deeds",
    ItemKind.TIER.value: "Tier",
    ItemKind.BADGE.value: "Badge",
    ItemKind.TITLE.value: "Kindness Hero title",
}


def live_key(share_id: uuid.UUID, version: int, size: _render.Size) -> str:
    return f"{LIVE}{share_id}/{version}-{size}.png"


def held_key(share_id: uuid.UUID, version: int, size: _render.Size) -> str:
    return f"{HELD}{share_id}/{version}-{size}.png"


async def upload(
    storage: ObjectStorage,
    share_id: uuid.UUID,
    version: int,
    content: CardContent,
    avatar: bytes | None,
) -> None:
    """Render both sizes and store them under ``version``."""
    for size in NAMES:
        data = await asyncio.to_thread(_render.render_card, content, avatar, size)
        await storage.put_bytes(
            live_key(share_id, version, size), data, CONTENT_TYPE, CACHE_CONTROL
        )


async def delete_version(storage: ObjectStorage, share_id: uuid.UUID, version: int) -> None:
    """Best effort: a leftover has no public route and is swept by the purge."""
    for size in NAMES:
        try:
            await storage.delete(live_key(share_id, version, size))
        except Exception as exc:
            log.warning(
                "showcase share %s: deleting version %s failed (%s)", share_id, version, type(exc)
            )


async def read_live(
    storage: ObjectStorage, share_id: uuid.UUID, version: int, size: _render.Size
) -> bytes | None:
    try:
        return await storage.get_bytes(live_key(share_id, version, size), MAX_IMAGE_BYTES)
    except Exception:
        return None


def backoff(attempts: int) -> timedelta:
    """The wait after the ``attempts``-th failure (1 -> 30 s, doubling, at most 1 hour)."""
    doublings: int = min(max(attempts - 1, 0), 16)  # bounded, so it never overflows
    wait: timedelta = BACKOFF_FIRST * (1 << doublings)
    return min(wait, BACKOFF_MAX)


def scrub(share: ShowcaseShare) -> None:
    """Drop the card text (name, city, area, handle, picture reference, labels) from
    ``rendered_state`` and keep only the item kinds with generic labels (SEC6C-L3, Q107 "every
    derivative"). Ids, timestamps and the revoke reason stay for audit."""
    if share.rendered_state is None:
        return
    kinds = [i.get("kind") for i in share.rendered_state.get("items") or []]
    share.rendered_state = {
        "items": [{"kind": k, "label": GENERIC_LABELS[k]} for k in kinds if k in GENERIC_LABELS],
        "scrubbed": True,
    }


async def _hold_objects(storage: ObjectStorage, share: ShowcaseShare) -> None:
    if share.card_version == 0:
        return
    for size in NAMES:
        src = live_key(share.id, share.card_version, size)
        dst = held_key(share.id, share.card_version, size)
        await move(storage, src, dst)


async def _lock(session: AsyncSession, share_id: uuid.UUID) -> ShowcaseShare | None:
    return await session.scalar(
        select(ShowcaseShare)
        .where(ShowcaseShare.id == share_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def hold_one(
    session: AsyncSession, storage: ObjectStorage, share_id: uuid.UUID, now: datetime
) -> bool:
    """Move one revoked share's images to held storage and set ``images_held_at``. Commits.
    False when storage fails: the failure is counted and the next try waits (``backoff``)."""
    share = await _lock(session, share_id)
    if share is None or share.revoked_at is None or share.images_held_at is not None:
        await session.commit()
        return True
    try:
        await _hold_objects(storage, share)
    except Exception as exc:
        share.hold_attempts += 1
        share.hold_retry_at = now + backoff(share.hold_attempts)
        await session.commit()
        log.warning(
            "showcase share %s: hold failed (%s, attempt %d); retried later",
            share_id,
            type(exc),
            share.hold_attempts,
        )
        return False
    share.images_held_at = now
    share.hold_retry_at = None
    await session.commit()
    return True


async def hold_pending(session: AsyncSession, storage: ObjectStorage, now: datetime) -> int:
    """One batch of revoked shares whose images are still live and not waiting out a backoff,
    fewest failures first. Returns how many were **held** (not attempted), so the job stops as
    soon as a batch has failures (SEC6C-M1)."""
    ids = list(
        await session.scalars(
            select(ShowcaseShare.id)
            .where(
                ShowcaseShare.revoked_at.is_not(None),
                ShowcaseShare.images_held_at.is_(None),
                or_(ShowcaseShare.hold_retry_at.is_(None), ShowcaseShare.hold_retry_at <= now),
            )
            .order_by(ShowcaseShare.hold_attempts, ShowcaseShare.revoked_at, ShowcaseShare.id)
            .limit(BATCH)
        )
    )
    await session.commit()
    held = 0
    for share_id in ids:
        if await hold_one(session, storage, share_id, now):
            held += 1
    return held


async def _purge_objects(storage: ObjectStorage, share: ShowcaseShare, now: datetime) -> bool:
    """Delete every object of the share (held copies, and any live leftovers), then check each
    is gone. True when nothing is left."""
    keys: set[str] = set()
    for version in range(1, share.card_version + 1):
        for size in NAMES:
            keys.add(held_key(share.id, version, size))
            keys.add(live_key(share.id, version, size))
    for prefix in (f"{HELD}{share.id}/", f"{LIVE}{share.id}/"):
        async for key in storage.list_older_than(prefix, now + timedelta(days=1)):
            keys.add(key)
    for key in sorted(keys):
        await storage.delete(key)
    for key in sorted(keys):
        if await storage.head(key) is not None:
            return False
    return True


async def _purge_failed(
    session: AsyncSession, share: ShowcaseShare, now: datetime, retention_days: int, why: str
) -> None:
    share.purge_attempts += 1
    share.purge_retry_at = now + backoff(share.purge_attempts)
    held_at = share.images_held_at
    await session.commit()
    overdue = held_at is not None and now - held_at > timedelta(days=retention_days + 1)
    (log.error if overdue else log.warning)(
        "showcase share %s: purge failed (%s, attempt %d)%s",
        share.id,
        why,
        share.purge_attempts,
        "; past retention + 1 day" if overdue else "",
    )


async def purge_due(
    session: AsyncSession, storage: ObjectStorage, retention_days: int, now: datetime
) -> int:
    """Delete held images older than the retention, record ``images_purged_at`` once a HEAD
    confirms they are gone, and scrub the card text. Shares that failed wait out a backoff and
    come after the others (SEC6C-L2). Commits per share. Returns how many were purged."""
    cutoff = now - timedelta(days=retention_days)
    ids = list(
        await session.scalars(
            select(ShowcaseShare.id)
            .where(
                ShowcaseShare.images_held_at.is_not(None),
                ShowcaseShare.images_held_at <= cutoff,
                ShowcaseShare.images_purged_at.is_(None),
                or_(ShowcaseShare.purge_retry_at.is_(None), ShowcaseShare.purge_retry_at <= now),
            )
            .order_by(ShowcaseShare.purge_attempts, ShowcaseShare.images_held_at, ShowcaseShare.id)
            .limit(BATCH)
        )
    )
    await session.commit()
    purged = 0
    for share_id in ids:
        share = await _lock(session, share_id)
        if share is None or share.images_purged_at is not None:
            await session.commit()
            continue
        try:
            gone = await _purge_objects(storage, share, now)
        except Exception as exc:
            await _purge_failed(session, share, now, retention_days, str(type(exc)))
            continue
        if not gone:
            await _purge_failed(session, share, now, retention_days, "objects still present")
            continue
        share.images_purged_at = now
        share.purge_retry_at = None
        scrub(share)
        await session.commit()
        purged += 1
    return purged
