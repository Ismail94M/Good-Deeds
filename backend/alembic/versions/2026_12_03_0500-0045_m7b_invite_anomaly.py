"""m7b invite anomaly detector

M7B (docs/M7B-DESIGN.md, D-M7B-4): enable the ``invite_anomaly`` fraud detector and add the M7B
in-person-QR thresholds (``qr_window_hours``, ``qr_max_per_inviter``) to the fraud config's
``invite_anomaly`` rules. Appends a new ``fraud`` config version merged onto the active one.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-03 05:00:00

"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0045"
down_revision: str | Sequence[str] | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

QR_RULES: dict[str, Any] = {"qr_window_hours": 24, "qr_max_per_inviter": 20}
SEED_REASON = "M7B (docs/M7B-DESIGN.md): enable invite_anomaly + QR burst thresholds"


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason) "
            "SELECT 'fraud', "
            "(SELECT max(version) + 1 FROM config_versions WHERE namespace='fraud'), "
            "values "
            "|| jsonb_build_object('detectors_enabled', "
            "(values->'detectors_enabled') || '{\"invite_anomaly\": true}'::jsonb) "
            "|| jsonb_build_object('invite_anomaly', "
            "(values->'invite_anomaly') || CAST(:qr AS jsonb)), "
            ":reason "
            "FROM config_versions WHERE namespace='fraud' ORDER BY version DESC LIMIT 1"
        ),
        {"qr": json.dumps(QR_RULES), "reason": SEED_REASON},
    )


def downgrade() -> None:
    op.execute("ALTER TABLE config_versions DISABLE TRIGGER config_versions_append_only")
    op.execute(
        "DELETE FROM config_versions WHERE namespace='fraud' AND version = "
        "(SELECT max(version) FROM config_versions WHERE namespace='fraud')"
    )
    op.execute("ALTER TABLE config_versions ENABLE TRIGGER config_versions_append_only")
