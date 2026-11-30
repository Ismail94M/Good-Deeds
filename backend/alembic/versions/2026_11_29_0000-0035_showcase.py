"""showcase

M6C (docs/M6C-DESIGN.md §4, D126 to D136; revision 2, PO approved 2026-11-29): the ``showcase``
module tables, the ``showcase`` v1 config, and ``linkedin`` as a feed share target (D131).

- ``showcase_shares``: one row per share; ``code`` unique (D130). Revocation columns are
  consistent (``revoked_has_reason``, ``revoked_by_only_if_revoked``); images are held only
  after a revoke and purged only after a hold (D135); ``rendered_state`` is set exactly when a
  card version exists. Partial indexes serve the render, hold and purge jobs. SEC6C (before
  the branch was pushed): ``*_attempts``/``*_retry_at`` backoff columns for the render, hold and
  purge jobs, the ``render_failed`` reason, and no ``post_text_hash`` (nothing of the post text
  is stored).
- ``showcase_share_items``: PK ``(share_id, position)``; ``ref_id`` exactly for badge and title
  items; one deed-count and one tier item per share, and each award once. Ranks are never an
  item kind (Q102).
- ``feed_shares.target`` gains ``linkedin`` (non-native enum: the CHECK constraint is replaced).

No table is append-only. Foreign keys use RESTRICT.

Downgrade drops the tables and the ``showcase`` config namespace, deletes ``linkedin`` share
rows and restores the old target CHECK.

Revision ID: 0035
Revises: 0034
Create Date: 2026-11-29 00:00:00

"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0035"
down_revision: str | Sequence[str] | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMESPACE = "showcase"
SEED_REASON = "M6C v1 (docs/M6C-DESIGN.md D134, Q101, Q102, Q107)"
SHOWCASE_V1: dict[str, Any] = {
    "enabled": True,
    "max_active_shares": 10,
    "max_items": 12,
    "rate_create_per_user_day": 20,
    "rate_preview_user": "60/3600",
    "rate_read_user": "120/60",
    "rate_page_ip": "120/60",
    "render_max_attempts": 5,
    "share_page_robots": "noindex",
    "allow_avatar": True,
    "revoked_image_retention_days": 7,
    "shareable_title_keys": ["hero"],
    "card_cache_seconds": 300,
}
REVOKE_REASONS = (
    "member",
    "award_withdrawn",
    "account_inactive",
    "nothing_valid",
    "admin",
    "render_failed",
)
ITEM_KINDS = ("deed_count", "tier", "badge", "title")
OLD_TARGETS = ("whatsapp", "copy_link", "web_share")
NEW_TARGETS = (*OLD_TARGETS, "linkedin")


def _enum(name: str, *values: str, length: int = 20) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=length)


def _now(name: str) -> sa.Column[Any]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _sql_list(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _targets(values: Sequence[str]) -> None:
    op.drop_constraint(op.f("ck_feed_shares_share_target"), "feed_shares", type_="check")
    op.create_check_constraint(
        op.f("ck_feed_shares_share_target"),
        "feed_shares",
        f"target IN ({_sql_list(values)})",
    )


def seed_config() -> None:
    """Insert ``showcase`` v1 only if the namespace has no rows yet (safe to re-run)."""
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason) "
            "SELECT CAST(:namespace AS varchar), 1, CAST(:values AS jsonb), :reason "
            "WHERE NOT EXISTS "
            "(SELECT 1 FROM config_versions WHERE namespace = CAST(:namespace AS varchar))"
        ),
        {"namespace": NAMESPACE, "values": json.dumps(SHOWCASE_V1), "reason": SEED_REASON},
    )


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "showcase_shares",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        _now("created_at"),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "revoked_reason", _enum("showcase_revoke_reason", *REVOKE_REASONS), nullable=True
        ),
        sa.Column("revoked_by", sa.Uuid(), nullable=True),
        sa.Column("images_held_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("images_purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("show_name", sa.Boolean(), nullable=False),
        sa.Column("show_avatar", sa.Boolean(), nullable=False),
        sa.Column("show_city", sa.Boolean(), nullable=False),
        sa.Column("show_area", sa.Boolean(), nullable=False),
        sa.Column("show_profile_link", sa.Boolean(), nullable=False),
        sa.Column("card_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rendered_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("render_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("view_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_viewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("render_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("render_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hold_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("hold_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purge_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("purge_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name=op.f("ck_showcase_shares_revoked_has_reason"),
        ),
        sa.CheckConstraint(
            "revoked_by IS NULL OR revoked_at IS NOT NULL",
            name=op.f("ck_showcase_shares_revoked_by_only_if_revoked"),
        ),
        sa.CheckConstraint(
            "images_held_at IS NULL OR revoked_at IS NOT NULL",
            name=op.f("ck_showcase_shares_held_only_if_revoked"),
        ),
        sa.CheckConstraint(
            "images_purged_at IS NULL OR images_held_at IS NOT NULL",
            name=op.f("ck_showcase_shares_purged_only_if_held"),
        ),
        sa.CheckConstraint(
            "card_version >= 0", name=op.f("ck_showcase_shares_card_version_non_negative")
        ),
        sa.CheckConstraint(
            "(card_version = 0) = (rendered_state IS NULL)",
            name=op.f("ck_showcase_shares_rendered_state_iff_version"),
        ),
        sa.CheckConstraint(
            "view_count >= 0", name=op.f("ck_showcase_shares_view_count_non_negative")
        ),
        sa.CheckConstraint(
            "render_attempts >= 0 AND hold_attempts >= 0 AND purge_attempts >= 0",
            name=op.f("ck_showcase_shares_attempts_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_showcase_shares_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_showcase_shares")),
        sa.UniqueConstraint("code", name=op.f("uq_showcase_shares_code")),
    )
    op.create_index(
        "ix_showcase_shares_user_created",
        "showcase_shares",
        ["user_id", sa.literal_column("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_showcase_shares_render_due",
        "showcase_shares",
        ["render_requested_at"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL AND render_requested_at IS NOT NULL"),
    )
    op.create_index(
        "ix_showcase_shares_hold_due",
        "showcase_shares",
        ["revoked_at"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NOT NULL AND images_held_at IS NULL"),
    )
    op.create_index(
        "ix_showcase_shares_purge_due",
        "showcase_shares",
        ["images_held_at"],
        unique=False,
        postgresql_where=sa.text("images_held_at IS NOT NULL AND images_purged_at IS NULL"),
    )

    op.create_table(
        "showcase_share_items",
        sa.Column("share_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("kind", _enum("showcase_item_kind", *ITEM_KINDS), nullable=False),
        sa.Column("ref_id", sa.Uuid(), nullable=True),
        sa.Column("value_at_share", sa.String(length=200), nullable=False),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_showcase_share_items_position_non_negative")
        ),
        sa.CheckConstraint(
            "(kind IN ('badge', 'title')) = (ref_id IS NOT NULL)",
            name=op.f("ck_showcase_share_items_ref_iff_award"),
        ),
        sa.ForeignKeyConstraint(
            ["share_id"],
            ["showcase_shares.id"],
            name=op.f("fk_showcase_share_items_share_id_showcase_shares"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("share_id", "position", name="pk_showcase_share_items"),
    )
    op.create_index(
        "uq_showcase_share_items_kind",
        "showcase_share_items",
        ["share_id", "kind"],
        unique=True,
        postgresql_where=sa.text("ref_id IS NULL"),
    )
    op.create_index(
        "uq_showcase_share_items_ref",
        "showcase_share_items",
        ["share_id", "ref_id"],
        unique=True,
        postgresql_where=sa.text("ref_id IS NOT NULL"),
    )

    _targets(NEW_TARGETS)
    seed_config()


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("ALTER TABLE config_versions DISABLE TRIGGER config_versions_append_only")
    op.execute(f"DELETE FROM config_versions WHERE namespace = '{NAMESPACE}'")
    op.execute("ALTER TABLE config_versions ENABLE TRIGGER config_versions_append_only")
    op.execute("DELETE FROM feed_shares WHERE target = 'linkedin'")
    _targets(OLD_TARGETS)
    op.drop_table("showcase_share_items")
    op.drop_table("showcase_shares")
