"""m6b email

M6B DB1 (docs/M6B-DESIGN.md §7, §9; PO decisions D137-D148 + architect D149-D151, 2026-12-01):
the email delivery channel beside the M6A notification row. Email-only milestone.

New tables (no table is append-only; rows are claimed, updated and purged):

- ``notification_deliveries``: one planned/attempted email. ``notification_id`` is the grouped
  in-app row it mirrors (NULL for account-safety email that has no in-app row, e.g. verification).
  ``email_category`` is one of the four M6B email categories (D149). ``status`` pending/sent/
  failed/skipped. Unique ``(notification_id, email_category)`` keeps one email per in-app group
  (D151); NULL ``notification_id`` rows are distinct, so verification/password rows are not
  deduped here (the token table makes verification single-use). Partial index drives the job
  claim. Stores no address, subject or body (D150). FK to users and notifications RESTRICT.
- ``email_suppressions``: keyed-hash of an address that must not be emailed, with why/where it
  came from (D145). PK is the hash, so it stores no plaintext address.
- ``notification_email_preferences``: PK ``(user_id, email_category)``; a missing row = the
  config default. The service refuses to switch off a locked (account_safety) category (D143).
- ``notification_daily_email_counts``: PK ``(user_id, day)``; the per-recipient daily email cap
  across categories (D146). ``(day)`` for the nightly purge.
- ``email_verifications``: single-use hashed verification tokens, 24 h TTL (D140). ``token_hash``
  unique; set-once ``consumed_at``. ``(created_at)`` for the purge.

Config:
- ``notifications``: next version = latest plus an ``email`` block (categories, the opt-out
  eligible kinds, caps, retry/backoff, suppression threshold). Appended only if the latest
  version lacks ``email``, so re-running is safe and a hand-published version is built on.
- ``identity``: next version = latest plus an ``email_verification`` block (ttl, request rate).

``users.email_verified_at`` already exists (migration 0002) and is already populated (OAuth
verified at creation, password NULL); M6B does not touch it here.

Downgrade drops the five tables and appends config versions without the added blocks.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-01 00:00:00

"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0036"
down_revision: str | Sequence[str] | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# In creation order (downgrade drops them in reverse).
TABLES = (
    "notification_deliveries",
    "email_suppressions",
    "notification_email_preferences",
    "notification_daily_email_counts",
    "email_verifications",
)

EMAIL_CATEGORIES = ("account_safety", "recognition", "reviews", "moderation")
DELIVERY_STATUS = ("pending", "sent", "failed", "skipped")
SUPPRESSION_REASON = ("bounce", "complaint", "manual", "hard_failures")
SUPPRESSION_SOURCE = ("ses_sns", "job", "admin")

# The opt-out kinds that email by default (D141/§4). account_safety kinds (password_changed and
# email verification) always email and are not listed here.
EMAIL_KINDS = [
    "recognised",
    "title_awarded",
    "review_update",
    "photo_removed",
    "comment_removed",
    "avatar_removed",
]

NOTIF_NS = "notifications"
NOTIF_KEY = "email"
NOTIF_EMAIL: dict[str, Any] = {
    "enabled": True,
    # The opt-out kinds that email (within the code-declared eligible set). Tunable here.
    "kinds": EMAIL_KINDS,
    # D149: purpose-built email categories. account_safety is locked (mandatory).
    "categories": {
        "account_safety": {"default": True, "locked": True},
        "recognition": {"default": True, "locked": False},
        "reviews": {"default": True, "locked": False},
        "moderation": {"default": True, "locked": False},
    },
    "daily_email_cap": 20,  # D146, per recipient across categories
    "send_batch": 50,
    "send_max_attempts": 5,
    "backoff_seconds": [60, 300, 1800, 7200],  # D146
    "hard_failure_suppress_threshold": 3,  # D145
}

IDENTITY_NS = "identity"
IDENTITY_KEY = "email_verification"
IDENTITY_EMAIL_VERIFY: dict[str, Any] = {
    "ttl_hours": 24,  # D140
    "rate_request": "5/3600",
}

NOTIF_UP_REASON = "M6B D137-D151: email delivery config (docs/M6B-DESIGN.md §9)"
NOTIF_DOWN_REASON = "Rollback of 0036: notifications.email removed"
IDENTITY_UP_REASON = "M6B D140: email verification config (docs/M6B-DESIGN.md §9)"
IDENTITY_DOWN_REASON = "Rollback of 0036: identity.email_verification removed"

_LATEST = (
    "FROM config_versions AS latest "
    "WHERE latest.namespace = CAST(:namespace AS varchar) "
    "AND latest.version = (SELECT max(version) FROM config_versions "
    "WHERE namespace = CAST(:namespace AS varchar)) "
)


def _enum(name: str, *values: str, length: int = 20) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=length)


def _users_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["user_id"], ["users.id"], name=op.f(f"fk_{table}_user_id_users"), ondelete="RESTRICT"
    )


def _now(name: str) -> sa.Column[Any]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _add_block(namespace: str, key: str, block: dict[str, Any], reason: str) -> None:
    """Append a new config version = latest with ``values[key]`` set to ``block``, only if the
    latest version lacks ``key`` (safe to re-run; builds on a hand-published version)."""
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason, created_by) "
            "SELECT latest.namespace, latest.version + 1, "
            "jsonb_set(latest.values, CAST(:path AS text[]), CAST(:block AS jsonb)), :reason, NULL "
            + _LATEST
            + "AND NOT (latest.values ? CAST(:key AS text))"
        ),
        {
            "namespace": namespace,
            "path": "{" + key + "}",
            "block": json.dumps(block),
            "key": key,
            "reason": reason,
        },
    )


def _remove_block(namespace: str, key: str, reason: str) -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason, created_by) "
            "SELECT latest.namespace, latest.version + 1, "
            "latest.values - CAST(:key AS text), :reason, NULL "
            + _LATEST
            + "AND (latest.values ? CAST(:key AS text))"
        ),
        {"namespace": namespace, "key": key, "reason": reason},
    )


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("notification_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("email_category", _enum("email_category", *EMAIL_CATEGORIES), nullable=False),
        sa.Column(
            "status",
            _enum("email_delivery_status", *DELIVERY_STATUS),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("attempts", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_message_id", sa.String(length=255), nullable=True),
        sa.Column("failure_reason", sa.String(length=255), nullable=True),
        _now("created_at"),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "attempts >= 0", name=op.f("ck_notification_deliveries_attempts_non_negative")
        ),
        sa.CheckConstraint(
            "(status = 'sent') = (sent_at IS NOT NULL)",
            name=op.f("ck_notification_deliveries_sent_fields"),
        ),
        _users_fk("notification_deliveries"),
        sa.ForeignKeyConstraint(
            ["notification_id"],
            ["notifications.id"],
            name=op.f("fk_notification_deliveries_notification_id_notifications"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification_deliveries")),
        sa.UniqueConstraint(
            "notification_id", "email_category", name="uq_notification_deliveries_group"
        ),
    )
    op.create_index(
        "ix_notification_deliveries_due",
        "notification_deliveries",
        ["next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )

    op.create_table(
        "email_suppressions",
        sa.Column("address_hash", sa.String(length=64), nullable=False),
        sa.Column("reason", _enum("email_suppression_reason", *SUPPRESSION_REASON), nullable=False),
        sa.Column("source", _enum("email_suppression_source", *SUPPRESSION_SOURCE), nullable=False),
        _now("created_at"),
        sa.PrimaryKeyConstraint("address_hash", name=op.f("pk_email_suppressions")),
    )

    op.create_table(
        "notification_email_preferences",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("email_category", _enum("email_category", *EMAIL_CATEGORIES), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        _now("updated_at"),
        _users_fk("notification_email_preferences"),
        sa.PrimaryKeyConstraint(
            "user_id", "email_category", name="pk_notification_email_preferences"
        ),
    )

    op.create_table(
        "notification_daily_email_counts",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("count", sa.SmallInteger(), server_default="0", nullable=False),
        sa.CheckConstraint(
            "count >= 0", name=op.f("ck_notification_daily_email_counts_count_non_negative")
        ),
        _users_fk("notification_daily_email_counts"),
        sa.PrimaryKeyConstraint("user_id", "day", name="pk_notification_daily_email_counts"),
    )
    op.create_index(
        "ix_notification_daily_email_counts_day",
        "notification_daily_email_counts",
        ["day"],
        unique=False,
    )

    op.create_table(
        "email_verifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        _now("created_at"),
        _users_fk("email_verifications"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_verifications")),
        sa.UniqueConstraint("token_hash", name="uq_email_verifications_token_hash"),
    )
    op.create_index(
        "ix_email_verifications_user_id", "email_verifications", ["user_id"], unique=False
    )
    op.create_index(
        "ix_email_verifications_created_at", "email_verifications", ["created_at"], unique=False
    )

    _add_block(NOTIF_NS, NOTIF_KEY, NOTIF_EMAIL, NOTIF_UP_REASON)
    _add_block(IDENTITY_NS, IDENTITY_KEY, IDENTITY_EMAIL_VERIFY, IDENTITY_UP_REASON)


def downgrade() -> None:
    """Downgrade schema."""
    _remove_block(IDENTITY_NS, IDENTITY_KEY, IDENTITY_DOWN_REASON)
    _remove_block(NOTIF_NS, NOTIF_KEY, NOTIF_DOWN_REASON)
    for table in reversed(TABLES):
        op.drop_table(table)
