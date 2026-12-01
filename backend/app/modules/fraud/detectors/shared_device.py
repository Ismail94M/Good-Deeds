"""Shared-device / shared-network concentration (PT-004; docs/pentest-reports PT-004-REMEDIATION).

A "star": several reporter accounts, all on one device or network, each verify the same doer,
pushing that doer toward a ward Kindness Hero title. ``reciprocal`` needs a deed each way,
``ring`` needs a cycle and ``concentration`` needs a points threshold, so a pure star slips
through. This detector flags a doer whose counted QR verifications in ``window_days`` come from
at least ``min_distinct_reporters`` distinct reporters sharing one ``device_hash`` or ``ip_hash``.

It opens a normal case (PO principle 1, D98): nothing changes for anyone until an admin reviews
and confirms. The device/network hashes are compared inside ``deeds.service`` and never leave it
(D95): this detector only ever sees user ids, deed ids and counts.
"""

import uuid
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import DomainEvent
from app.modules.deeds import service as deeds
from app.modules.fraud._limits import FraudConfig, SharedDeviceRules
from app.modules.fraud.detectors._graph import verified_trigger
from app.modules.fraud.detectors.base import Finding, SweepResult, SweepWindow, merge_findings
from app.modules.fraud.models import FlagCaseType


async def _findings_for_doer(
    session: AsyncSession, doer_id: uuid.UUID, at: datetime, rules: SharedDeviceRules
) -> list[Finding]:
    clusters = await deeds.doer_witness_device_clusters(
        session,
        doer_id=doer_id,
        since=at - timedelta(days=rules.window_days),
        until=at,
        min_distinct_reporters=rules.min_distinct_reporters,
    )
    findings = [
        Finding(
            case_type=FlagCaseType.SHARED_DEVICE,
            subject_ids=frozenset({doer_id}) | cluster.reporter_ids,
            deed_ids=cluster.deed_ids,
            signal={"shared_reporters": len(cluster.reporter_ids), "by": cluster.by},
            # One case per doer even if both a device and a network cluster fire.
            join_overlapping=True,
        )
        for cluster in clusters
    ]
    return merge_findings(findings)


class SharedDeviceDetector:
    name = "shared_device"
    case_type = FlagCaseType.SHARED_DEVICE

    async def on_event(
        self, session: AsyncSession, event: DomainEvent, config: FraudConfig
    ) -> list[Finding]:
        trigger = await verified_trigger(session, event)
        if trigger is None:
            return []
        return await _findings_for_doer(
            session, trigger.doer_id, trigger.verified_at, config.shared_device
        )

    async def sweep(
        self, session: AsyncSession, window: SweepWindow, config: FraudConfig
    ) -> SweepResult:
        """Re-check every doer verified in the window, as of the window end."""
        rules = config.shared_device
        triggers = await deeds.verified_edges(session, since=window.since, until=window.until)
        findings: list[Finding] = []
        for doer_id in {e.doer_id for e in triggers}:
            findings.extend(await _findings_for_doer(session, doer_id, window.until, rules))
        return SweepResult(findings=merge_findings(findings), edges_scanned=len(triggers))

    def sweep_days(self, config: FraudConfig) -> int:
        return config.shared_device.window_days
