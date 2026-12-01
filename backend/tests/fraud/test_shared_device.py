"""PT-004: the shared-device / shared-network concentration detector.

A "star" — several reporter accounts on one device/network each verifying the same doer —
opens a ``shared_device`` case; distinct devices or too few reporters do not. The deeds helper
can't set a scan's device hash, so the tests set ``qr_scans.device_hash`` directly to build the
cluster.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deeds import service as deeds
from app.modules.fraud.models import FlagCaseType
from tests.deeds.helpers import Member, members
from tests.fraud.helpers import DAY, case_deeds, cases_touching, deed, run_fraud


async def _star(
    session: AsyncSession,
    reporters: list[Member],
    doer: Member,
    *,
    device: str | None,
    now: datetime,
) -> list[uuid.UUID]:
    """One deed from each reporter to the doer; optionally force a shared device hash."""
    deed_ids = []
    for i, reporter in enumerate(reporters):
        deed_ids.append(await deed(session, reporter, doer, now - i * DAY))
    if device is not None:
        await session.execute(
            text(
                "UPDATE qr_scans SET device_hash = :d "
                "WHERE id IN (SELECT scan_id FROM deeds WHERE id = ANY(:ids))"
            ),
            {"d": device, "ids": deed_ids},
        )
        await session.flush()
    return deed_ids


async def test_star_on_one_device_opens_a_case(session: AsyncSession) -> None:
    doer, r1, r2, r3 = await members(session, 4)
    now = datetime.now(UTC)
    deed_ids = await _star(session, [r1, r2, r3], doer, device="star-device", now=now)
    await run_fraud(session, *deed_ids)

    shared = [
        c for c in await cases_touching(session, deed_ids) if c.type == FlagCaseType.SHARED_DEVICE
    ]
    assert len(shared) == 1
    assert await case_deeds(session, shared[0].id) == set(deed_ids)


async def test_distinct_devices_do_not_flag(session: AsyncSession) -> None:
    doer, r1, r2, r3 = await members(session, 4)
    now = datetime.now(UTC)
    deed_ids: list[uuid.UUID] = []
    for i, reporter in enumerate((r1, r2, r3)):
        did = await deed(session, reporter, doer, now - i * DAY)
        await session.execute(
            text(
                "UPDATE qr_scans SET device_hash = :d, ip_hash = :p "
                "WHERE id = (SELECT scan_id FROM deeds WHERE id = :id)"
            ),
            {"d": f"device-{i}", "p": f"ip-{i}", "id": did},
        )
        deed_ids.append(did)
    await session.flush()
    await run_fraud(session, *deed_ids)
    assert not [
        c for c in await cases_touching(session, deed_ids) if c.type == FlagCaseType.SHARED_DEVICE
    ]


async def test_below_threshold_does_not_flag(session: AsyncSession) -> None:
    # Two reporters share a device, but the threshold is three distinct reporters.
    doer, r1, r2 = await members(session, 3)
    now = datetime.now(UTC)
    deed_ids = await _star(session, [r1, r2], doer, device="pair-device", now=now)
    await run_fraud(session, *deed_ids)
    assert not [
        c for c in await cases_touching(session, deed_ids) if c.type == FlagCaseType.SHARED_DEVICE
    ]


async def test_read_returns_clusters_without_hashes(session: AsyncSession) -> None:
    doer, r1, r2, r3 = await members(session, 4)
    now = datetime.now(UTC)
    deed_ids = await _star(session, [r1, r2, r3], doer, device="star-device", now=now)
    clusters = await deeds.doer_witness_device_clusters(
        session,
        doer_id=doer.user_id,
        since=now - timedelta(days=30),
        until=now + timedelta(minutes=1),
        min_distinct_reporters=3,
    )
    device_clusters = [c for c in clusters if c.by == "device"]
    assert len(device_clusters) == 1
    assert device_clusters[0].reporter_ids == {r1.user_id, r2.user_id, r3.user_id}
    assert device_clusters[0].deed_ids == set(deed_ids)
