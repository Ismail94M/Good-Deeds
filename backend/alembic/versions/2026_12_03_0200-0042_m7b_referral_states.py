"""m7b referral confirmation states

M7B (docs/M7B-DESIGN.md): the referral confirmation lifecycle. Replaces the M7A ``pending``/
``credited`` statuses with ``awaiting_confirmation``/``confirmed``/``declined``/``expired`` (credit
is now tracked by ``credit_deed_id`` independent of status, D-M7B-5), adds the ``source`` (link|qr),
the confirmation timestamps, the optional recognition note, a partial unique on *active* referrals
(so a declined/expired invitee can be re-invited, O3), the expiry-sweep index, and bumps the
``referral`` config with ``confirm_expiry_days`` + ``recognition_kinds``.

Backward compat: existing link referrals (``pending``/``credited``) map to ``confirmed`` (credit, if
any, already recorded in ``credit_deed_id``).

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-03 02:00:00

"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042"
down_revision: str | Sequence[str] | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_REFERRAL_KEYS = {
    "confirm_expiry_days": 7,
    "recognition_kinds": [
        "helped_someone",
        "kind_neighbour",
        "trusted_friend",
        "met_at_event",
        "other",
    ],
}
SEED_REASON = "M7B (docs/M7B-DESIGN.md): confirm_expiry_days + recognition_kinds"


def upgrade() -> None:
    # 1. New columns.
    op.add_column(
        "referrals",
        sa.Column("source", sa.String(20), nullable=False, server_default="link"),
    )
    op.add_column("referrals", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("referrals", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("referrals", sa.Column("declined_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("referrals", sa.Column("recognition_kind", sa.String(40), nullable=True))
    op.add_column("referrals", sa.Column("recognition_note", sa.String(500), nullable=True))
    op.create_check_constraint("referral_source", "referrals", "source IN ('link', 'qr')")

    # 2. Widen status (``awaiting_confirmation`` is 21 chars), migrate values, swap the check.
    op.alter_column(
        "referrals", "status", type_=sa.String(30), existing_type=sa.String(20)
    )
    op.drop_constraint("referral_status", "referrals", type_="check")
    op.execute(
        "UPDATE referrals SET status='confirmed', confirmed_at=COALESCE(confirmed_at, created_at) "
        "WHERE status IN ('pending', 'credited')"
    )
    op.create_check_constraint(
        "referral_status",
        "referrals",
        "status IN ('awaiting_confirmation', 'confirmed', 'declined', 'expired')",
    )
    op.alter_column("referrals", "status", server_default="confirmed")

    # 3. Credit is tracked by the deed id + time, independent of status.
    op.drop_constraint("credited_has_deed", "referrals", type_="check")
    op.create_check_constraint(
        "credit_consistent", "referrals", "(credit_deed_id IS NULL) = (credited_at IS NULL)"
    )

    # 4. One *active* referral per invitee (allows re-invite after decline/expiry).
    op.drop_constraint("uq_referrals_invitee_user_id", "referrals", type_="unique")
    op.create_index(
        "uq_referrals_active_invitee",
        "referrals",
        ["invitee_user_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('awaiting_confirmation', 'confirmed')"),
    )
    op.create_index(
        "ix_referrals_awaiting_expires_at",
        "referrals",
        ["expires_at"],
        postgresql_where=sa.text("status = 'awaiting_confirmation'"),
    )

    # 5. referral config: append a new version merging the new keys onto the active one.
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason) "
            "SELECT 'referral', "
            "(SELECT max(version) + 1 FROM config_versions WHERE namespace='referral'), "
            "values || CAST(:new AS jsonb), :reason "
            "FROM config_versions WHERE namespace='referral' "
            "ORDER BY version DESC LIMIT 1"
        ),
        {"new": json.dumps(NEW_REFERRAL_KEYS), "reason": SEED_REASON},
    )


def downgrade() -> None:
    op.execute("ALTER TABLE config_versions DISABLE TRIGGER config_versions_append_only")
    op.execute(
        "DELETE FROM config_versions WHERE namespace='referral' AND version = "
        "(SELECT max(version) FROM config_versions WHERE namespace='referral')"
    )
    op.execute("ALTER TABLE config_versions ENABLE TRIGGER config_versions_append_only")

    op.drop_index("ix_referrals_awaiting_expires_at", table_name="referrals")
    op.drop_index("uq_referrals_active_invitee", table_name="referrals")
    op.create_unique_constraint("uq_referrals_invitee_user_id", "referrals", ["invitee_user_id"])

    op.drop_constraint("credit_consistent", "referrals", type_="check")
    op.drop_constraint("referral_status", "referrals", type_="check")
    op.execute(
        "UPDATE referrals SET status = CASE WHEN credit_deed_id IS NOT NULL THEN 'credited' "
        "ELSE 'pending' END "
        "WHERE status IN ('awaiting_confirmation', 'confirmed', 'declined', 'expired')"
    )
    op.create_check_constraint("referral_status", "referrals", "status IN ('pending', 'credited')")
    op.alter_column("referrals", "status", server_default="pending")
    op.alter_column("referrals", "status", type_=sa.String(20), existing_type=sa.String(30))
    op.create_check_constraint(
        "credited_has_deed", "referrals", "(status = 'credited') = (credit_deed_id IS NOT NULL)"
    )

    op.drop_constraint("referral_source", "referrals", type_="check")
    for col in (
        "recognition_note",
        "recognition_kind",
        "declined_at",
        "confirmed_at",
        "expires_at",
        "source",
    ):
        op.drop_column("referrals", col)
