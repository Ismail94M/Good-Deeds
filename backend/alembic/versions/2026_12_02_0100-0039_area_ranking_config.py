"""area_ranking config (M6d §10)

Seeds the ``area_ranking`` config namespace v1 (docs/M6D-DESIGN.md §10, PO-approved 2026-12-02):
the fair, log-scaled composite that ranks areas against each other — weights, minimum-sample
thresholds, rolling periods and page size. No tables (the ranking reads aggregate the existing
``points_ledger``); no population normalization in v1 (Q9); the beneficiary weight is reserved at
0 until a reliable source exists.

Downgrade removes the ``area_ranking`` namespace.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-02 01:00:00

"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0039"
down_revision: str | Sequence[str] | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMESPACE = "area_ranking"
SEED_REASON = "M6d v1 (docs/M6D-DESIGN.md §10; fair area ranking, PO 2026-12-02)"
AREA_RANKING_V1: dict[str, Any] = {
    "enabled": True,
    "weight_deeds": 1.0,
    "weight_impact": 1.0,
    "weight_contributors": 1.5,
    "weight_beneficiaries": 0.0,
    "weight_consistency": 1.0,
    "min_deeds": 3,
    "min_contributors": 2,
    "period_days": [7, 30, 90, 365],
    "page_size": 50,
}


def seed_config() -> None:
    """Insert ``area_ranking`` v1 only if the namespace has no rows yet (safe to re-run)."""
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason) "
            "SELECT CAST(:namespace AS varchar), 1, CAST(:values AS jsonb), :reason "
            "WHERE NOT EXISTS "
            "(SELECT 1 FROM config_versions WHERE namespace = CAST(:namespace AS varchar))"
        ),
        {"namespace": NAMESPACE, "values": json.dumps(AREA_RANKING_V1), "reason": SEED_REASON},
    )


def upgrade() -> None:
    """Upgrade schema."""
    seed_config()


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("ALTER TABLE config_versions DISABLE TRIGGER config_versions_append_only")
    op.execute(f"DELETE FROM config_versions WHERE namespace = '{NAMESPACE}'")
    op.execute("ALTER TABLE config_versions ENABLE TRIGGER config_versions_append_only")
