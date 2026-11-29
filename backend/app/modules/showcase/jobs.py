"""Background jobs of the showcase module (queue ``showcase``; D129, D135).

- ``render_pending`` (every 5 s): draw due cards (new shares, lowered values, picture changes).
- ``hold_revoked`` (every 10 s): move switched-off shares' images to ``showcase/held/`` (a
  revoking request already tries right after its commit; this catches handler revokes and
  failures).
- ``recheck_live`` (hourly): re-check every live share (D127), for changes with no event.
- ``purge_revoked_images`` (daily): delete held images after ``revoked_image_retention_days``,
  verify with HEAD and record ``images_purged_at`` (Q107).
"""

import uuid
from datetime import UTC, datetime

from app.core.db import SessionLocal
from app.core.jobs import job_app
from app.core.storage import get_storage
from app.modules.showcase import _images, _shares
from app.modules.showcase._limits import load_showcase

RENDER_BATCH = 5
RENDER_BATCHES_PER_RUN = 10
RECHECK_BATCH = 100


@job_app.periodic(cron="* * * * * */5", periodic_id="showcase_render_pending")
@job_app.task(
    name="showcase.render_pending", queue="showcase", queueing_lock="showcase_render_pending"
)
async def render_pending(timestamp: int) -> int:
    storage = get_storage()
    total = 0
    for _ in range(RENDER_BATCHES_PER_RUN):
        async with SessionLocal() as session:
            _, config = await load_showcase(session)
            count = await _shares.render_due(
                session, storage, config, datetime.now(UTC), RENDER_BATCH
            )
        total += count
        if count < RENDER_BATCH:
            break
    return total


@job_app.periodic(cron="* * * * * */10", periodic_id="showcase_hold_revoked")
@job_app.task(name="showcase.hold_revoked", queue="showcase", queueing_lock="showcase_hold_revoked")
async def hold_revoked(timestamp: int) -> int:
    storage = get_storage()
    total = 0
    while True:
        async with SessionLocal() as session:
            count = await _images.hold_pending(session, storage, datetime.now(UTC))
        total += count
        if count < _images.BATCH:
            return total


@job_app.periodic(cron="23 * * * *", periodic_id="showcase_recheck_live")
@job_app.task(name="showcase.recheck_live", queue="showcase", queueing_lock="showcase_recheck_live")
async def recheck_live(timestamp: int) -> int:
    total = 0
    after: uuid.UUID | None = None
    while True:
        async with SessionLocal() as session:
            _, config = await load_showcase(session)
            ids = await _shares.recheck_batch(
                session, config, datetime.now(UTC), after, RECHECK_BATCH
            )
        total += len(ids)
        if len(ids) < RECHECK_BATCH:
            return total
        after = ids[-1]


# Procrastinate's cron is in UTC: 21:40 UTC is 03:10 IST.
@job_app.periodic(cron="40 21 * * *", periodic_id="showcase_purge_revoked_images")
@job_app.task(
    name="showcase.purge_revoked_images",
    queue="showcase",
    queueing_lock="showcase_purge_revoked_images",
)
async def purge_revoked_images(timestamp: int) -> int:
    storage = get_storage()
    total = 0
    while True:
        async with SessionLocal() as session:
            _, config = await load_showcase(session)
            count = await _images.purge_due(
                session, storage, config.revoked_image_retention_days, datetime.now(UTC)
            )
        total += count
        if count < _images.BATCH:
            return total
