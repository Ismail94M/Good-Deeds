"""geo config (M6d)

Seeds the ``geo`` config namespace v1 (docs/M6D-DESIGN.md §5, PO-approved 2026-12-02): the
geographic intelligence & visualization feature's tuning — anonymity thresholds, the scatter
display-coordinate method, rate limits, rolling periods and payload caps.

No tables in this migration: the first map reads reuse existing ward geometry (``areas``) and
need no schema change. Full anonymity (Revision 2026-12-02) is a code invariant, not a config
toggle; these values only tune precision, thresholds and limits.

Downgrade removes the ``geo`` namespace.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-02 00:00:00

"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0038"
down_revision: str | Sequence[str] | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMESPACE = "geo"
SEED_REASON = "M6d v1 (docs/M6D-DESIGN.md §5; anonymity per Revision 2026-12-02)"
GEO_V1: dict[str, Any] = {
    "enabled": True,
    "rate_read_user": "120/60",
    "rate_read_ip": "240/60",
    "boundary_simplify_degrees": 0.0002,
    "min_ward_points": 5,
    "min_cell_count": 5,
    "per_doer_ward_cap": 3,
    "displacement": "ward_jitter",
    "grid_snap_degrees": 0.005,
    "max_points": 5000,
    "sensitive_categories": ["medical_help"],
    "period_days": [7, 30, 90, 365],
    "bbox_min_span_degrees": 0.01,
}


def seed_config() -> None:
    """Insert ``geo`` v1 only if the namespace has no rows yet (safe to re-run)."""
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason) "
            "SELECT CAST(:namespace AS varchar), 1, CAST(:values AS jsonb), :reason "
            "WHERE NOT EXISTS "
            "(SELECT 1 FROM config_versions WHERE namespace = CAST(:namespace AS varchar))"
        ),
        {"namespace": NAMESPACE, "values": json.dumps(GEO_V1), "reason": SEED_REASON},
    )


def upgrade() -> None:
    """Upgrade schema."""
    seed_config()


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("ALTER TABLE config_versions DISABLE TRIGGER config_versions_append_only")
    op.execute(f"DELETE FROM config_versions WHERE namespace = '{NAMESPACE}'")
    op.execute("ALTER TABLE config_versions ENABLE TRIGGER config_versions_append_only")
