"""Card image objects and their lifecycle (D129, D135, Q107).

- Live images: ``showcase/live/{share_id}/{card_version}-{og|square}.png``, served only through
  S7 for the share's current ``card_version`` and only while the stored ``rendered_state``
  matches the live re-check.
- On any revoke the images move at once to ``showcase/held/{share_id}/...``, which has no public
  route: ``hold_pending`` runs right after a revoking request commits, and the
  ``showcase.hold_revoked`` job retries anything left every 10 seconds. S6/S7 are neutral from
  the moment ``revoked_at`` is set, whatever the objects' state.
- ``purge_due`` deletes held images ``revoked_image_retention_days`` after the hold, checks
  with a HEAD request that every one is gone and only then sets ``images_purged_at``.
- A re-render writes the next version and deletes the superseded one at once (it belongs to a
  share that is still live; old ``card_version`` URLs already get the neutral image).
"""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import ObjectStorage, move
from app.modules.showcase import _render
from app.modules.showcase._content import CardContent
from app.modules.showcase.models import ShowcaseShare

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


async def _hold_objects(storage: ObjectStorage, share: ShowcaseShare) -> None:
    if share.card_version == 0:
        return
    for size in NAMES:
        src = live_key(share.id, share.card_version, size)
        dst = held_key(share.id, share.card_version, size)
        await move(storage, src, dst)


async def hold_one(
    session: AsyncSession, storage: ObjectStorage, share_id: uuid.UUID, now: datetime
) -> bool:
    """Move one revoked share's images to held storage and set ``images_held_at``. Commits.
    False (left for the job) when storage fails."""
    share = await session.scalar(
        select(ShowcaseShare)
        .where(ShowcaseShare.id == share_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if share is None or share.revoked_at is None or share.images_held_at is not None:
        await session.commit()
        return True
    try:
        await _hold_objects(storage, share)
    except Exception as exc:
        await session.commit()  # nothing changed yet; releases the row lock
        log.warning("showcase share %s: hold failed (%s); retried later", share_id, type(exc))
        return False
    share.images_held_at = now
    await session.commit()
    return True


async def hold_pending(session: AsyncSession, storage: ObjectStorage, now: datetime) -> int:
    """Hold every revoked share whose images are still live (one attempt each). Returns how many
    were attempted."""
    ids = list(
        await session.scalars(
            select(ShowcaseShare.id)
            .where(ShowcaseShare.revoked_at.is_not(None), ShowcaseShare.images_held_at.is_(None))
            .order_by(ShowcaseShare.revoked_at)
            .limit(BATCH)
        )
    )
    await session.commit()
    for share_id in ids:
        await hold_one(session, storage, share_id, now)
    return len(ids)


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


async def purge_due(
    session: AsyncSession, storage: ObjectStorage, retention_days: int, now: datetime
) -> int:
    """Delete held images older than the retention and record ``images_purged_at`` once a HEAD
    confirms they are gone. Commits per share. Returns how many shares were purged."""
    cutoff = now - timedelta(days=retention_days)
    ids = list(
        await session.scalars(
            select(ShowcaseShare.id)
            .where(
                ShowcaseShare.images_held_at.is_not(None),
                ShowcaseShare.images_held_at <= cutoff,
                ShowcaseShare.images_purged_at.is_(None),
            )
            .order_by(ShowcaseShare.images_held_at)
            .limit(BATCH)
        )
    )
    await session.commit()
    purged = 0
    for share_id in ids:
        share = await session.scalar(
            select(ShowcaseShare)
            .where(ShowcaseShare.id == share_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if share is None or share.images_purged_at is not None:
            await session.commit()
            continue
        try:
            gone = await _purge_objects(storage, share, now)
        except Exception as exc:
            await session.commit()  # nothing changed yet; releases the row lock
            log.warning("showcase share %s: purge failed (%s); retried later", share_id, type(exc))
            continue
        if not gone:
            await session.commit()  # nothing changed yet; releases the row lock
            log.warning("showcase share %s: objects still present after delete", share_id)
            continue
        share.images_purged_at = now
        await session.commit()
        purged += 1
    return purged
