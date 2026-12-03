"""m7a referral pair-day index

M7A (docs/M7A-DESIGN.md): exclude ``referral`` credit deeds from the ``uq_deeds_pair_day`` unique
index. An inviter can earn several referral deeds in one IST day, all with the same system reporter,
so the (doer, reporter, day) uniqueness must not block them. Duplicate referral credit is prevented
at the ``referrals`` level (unique ``invitee_user_id``) instead.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-03 01:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0041"
down_revision: str | Sequence[str] | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("uq_deeds_pair_day", table_name="deeds")
    op.create_index(
        "uq_deeds_pair_day",
        "deeds",
        ["doer_user_id", "reporter_user_id", "report_day"],
        unique=True,
        postgresql_where=sa.text("doer_user_id IS NOT NULL AND verification_method <> 'referral'"),
    )


def downgrade() -> None:
    op.drop_index("uq_deeds_pair_day", table_name="deeds")
    op.create_index(
        "uq_deeds_pair_day",
        "deeds",
        ["doer_user_id", "reporter_user_id", "report_day"],
        unique=True,
        postgresql_where=sa.text("doer_user_id IS NOT NULL"),
    )
