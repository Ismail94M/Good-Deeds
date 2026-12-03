"""m7a referral foundations

M7A (docs/M7A-DESIGN.md, PO-approved 2026-12-03): the inviter earns one Verified Deed when their
invitee completes a first independently-verified deed.

This migration lays the foundations:

- Adds ``referral`` to the ``deeds.verification_method`` check (a referral credit deed has no scan
  and no location; the existing ``qr_has_scan``/``qr_has_location`` checks only bind ``qr_scan``).
- Creates ``referrals`` (one row per inviter→invitee; ``invitee_user_id`` UNIQUE so each invitee
  credits at most once; ``not_self``; ``credited_has_deed``).
- Adds ``users.is_system`` and seeds one non-loginable "Good Deeds" system account — the reporter on
  every referral credit deed (keeps the invitee off the record).
- Seeds the ``referral`` config namespace v1.

Downgrade reverses all of it (safe only while no ``referral`` deeds exist).

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-03 00:00:00

"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0040"
down_revision: str | Sequence[str] | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMESPACE = "referral"
SEED_REASON = "M7A v1 (docs/M7A-DESIGN.md; referral as a Verified Deed, PO 2026-12-03)"
REFERRAL_V1: dict[str, Any] = {
    "enabled": True,
    "require_independent_reporter": True,
    "block_credit_on_shared_device": True,
    "credit_category": "community",
    # 0 = no cap; full prize eligibility (D-M7A-1). Raise in prod if farming appears.
    "prize_rank_monthly_cap": 0,
}

SYSTEM_HANDLE = "good-deeds"
SYSTEM_DISPLAY_NAME = "Good Deeds"


def upgrade() -> None:
    # 1. Allow the new verification_method value.
    op.drop_constraint("verification_method", "deeds", type_="check")
    op.create_check_constraint(
        "verification_method",
        "deeds",
        "verification_method::text = ANY (ARRAY['qr_scan', 'invite_accept', 'referral']::text[])",
    )

    # 2. The system account flag + the seeded "Good Deeds" account.
    op.add_column(
        "users",
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.get_bind().execute(
        sa.text(
            "INSERT INTO users (id, handle, display_name, city, is_system, role, status) "
            "SELECT gen_random_uuid(), CAST(:handle AS varchar), :name, :city, "
            "true, 'member', 'active' "
            "WHERE NOT EXISTS (SELECT 1 FROM users WHERE handle = CAST(:handle AS varchar))"
        ),
        {"handle": SYSTEM_HANDLE, "name": SYSTEM_DISPLAY_NAME, "city": "Bangalore"},
    )

    # 3. The referrals table.
    op.create_table(
        "referrals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("inviter_user_id", sa.Uuid(), nullable=False),
        sa.Column("invitee_user_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("qualifying_deed_id", sa.Uuid(), nullable=True),
        sa.Column("credit_deed_id", sa.Uuid(), nullable=True),
        sa.Column("credited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["inviter_user_id"],
            ["users.id"],
            name=op.f("fk_referrals_inviter_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invitee_user_id"],
            ["users.id"],
            name=op.f("fk_referrals_invitee_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["qualifying_deed_id"],
            ["deeds.id"],
            name=op.f("fk_referrals_qualifying_deed_id_deeds"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["credit_deed_id"],
            ["deeds.id"],
            name=op.f("fk_referrals_credit_deed_id_deeds"),
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("invitee_user_id", name=op.f("uq_referrals_invitee_user_id")),
        sa.CheckConstraint(
            "inviter_user_id <> invitee_user_id", name=op.f("ck_referrals_not_self")
        ),
        sa.CheckConstraint(
            "(status = 'credited') = (credit_deed_id IS NOT NULL)",
            name=op.f("ck_referrals_credited_has_deed"),
        ),
        sa.CheckConstraint(
            "status = ANY (ARRAY['pending', 'credited']::text[])",
            name=op.f("ck_referrals_referral_status"),
        ),
    )
    op.create_index("ix_referrals_inviter_user_id", "referrals", ["inviter_user_id"])
    op.create_index("ix_referrals_qualifying_deed_id", "referrals", ["qualifying_deed_id"])

    # 4. Seed the referral config namespace v1 (idempotent).
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason) "
            "SELECT CAST(:namespace AS varchar), 1, CAST(:values AS jsonb), :reason "
            "WHERE NOT EXISTS "
            "(SELECT 1 FROM config_versions WHERE namespace = CAST(:namespace AS varchar))"
        ),
        {"namespace": NAMESPACE, "values": json.dumps(REFERRAL_V1), "reason": SEED_REASON},
    )


def downgrade() -> None:
    op.execute("ALTER TABLE config_versions DISABLE TRIGGER config_versions_append_only")
    op.execute(f"DELETE FROM config_versions WHERE namespace = '{NAMESPACE}'")
    op.execute("ALTER TABLE config_versions ENABLE TRIGGER config_versions_append_only")

    op.drop_index("ix_referrals_qualifying_deed_id", table_name="referrals")
    op.drop_index("ix_referrals_inviter_user_id", table_name="referrals")
    op.drop_table("referrals")

    op.execute(f"DELETE FROM users WHERE handle = '{SYSTEM_HANDLE}' AND is_system")
    op.drop_column("users", "is_system")

    op.drop_constraint("verification_method", "deeds", type_="check")
    op.create_check_constraint(
        "verification_method",
        "deeds",
        "verification_method::text = ANY (ARRAY['qr_scan', 'invite_accept']::text[])",
    )
