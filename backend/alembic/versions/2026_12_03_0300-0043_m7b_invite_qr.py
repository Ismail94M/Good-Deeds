"""m7b invite qr

M7B (docs/M7B-DESIGN.md): the in-person invite QR. Seeds the ``invite_qr`` config namespace (30s
rotation, enabled) and creates ``invite_consumptions`` — one row per consumed (inviter, token-window)
so a replayed/screenshotted invite token can register at most once (D-M7B-1).

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-03 03:00:00

"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | Sequence[str] | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMESPACE = "invite_qr"
SEED_REASON = "M7B v1 (docs/M7B-DESIGN.md): in-person invite QR, 30s rotation"
INVITE_QR_V1: dict[str, Any] = {"enabled": True, "window_seconds": 30, "grace_windows": 1}


def upgrade() -> None:
    op.create_table(
        "invite_consumptions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("inviter_user_id", sa.Uuid(), nullable=False),
        sa.Column("window", sa.Integer(), nullable=False),
        sa.Column("invitee_user_id", sa.Uuid(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["inviter_user_id"],
            ["users.id"],
            name=op.f("fk_invite_consumptions_inviter_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invitee_user_id"],
            ["users.id"],
            name=op.f("fk_invite_consumptions_invitee_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "inviter_user_id", "window", name="uq_invite_consumptions_inviter_window"
        ),
    )
    op.create_index(
        "ix_invite_consumptions_inviter_user_id", "invite_consumptions", ["inviter_user_id"]
    )
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason) "
            "SELECT CAST(:namespace AS varchar), 1, CAST(:values AS jsonb), :reason "
            "WHERE NOT EXISTS "
            "(SELECT 1 FROM config_versions WHERE namespace = CAST(:namespace AS varchar))"
        ),
        {"namespace": NAMESPACE, "values": json.dumps(INVITE_QR_V1), "reason": SEED_REASON},
    )


def downgrade() -> None:
    op.execute("ALTER TABLE config_versions DISABLE TRIGGER config_versions_append_only")
    op.execute(f"DELETE FROM config_versions WHERE namespace = '{NAMESPACE}'")
    op.execute("ALTER TABLE config_versions ENABLE TRIGGER config_versions_append_only")
    op.drop_index("ix_invite_consumptions_inviter_user_id", table_name="invite_consumptions")
    op.drop_table("invite_consumptions")
