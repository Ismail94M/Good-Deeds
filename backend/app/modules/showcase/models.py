"""Showcase tables (docs/M6C-DESIGN.md §4, D127, D130, D135; migration 0035).

- ``showcase_shares``: one row per share. Nothing of the suggested post text is stored
  (SEC6C-L9). ``card_version`` is the version of the card images in ``showcase/live/`` (0 while
  the first render is pending); ``rendered_state`` is exactly what those images show, so a view
  can tell whether they still match the live re-check (D127). ``render_requested_at`` is set
  while a (re-)render is due. A revoke sets ``revoked_at`` and ``revoked_reason`` (and
  ``revoked_by`` for an admin); ``images_held_at`` records the move to ``showcase/held/`` and
  ``images_purged_at`` the checked deletion (D135).
- ``showcase_share_items``: the frozen selection with the values at share time (D127). Ranks are
  never an item kind (Q102).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    SmallInteger,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


def _enum(cls: type[StrEnum], name: str, length: int = 20) -> Enum:
    """A non-native enum stored as a string, with a CHECK constraint named ``ck_<table>_<name>``."""
    return Enum(
        cls,
        create_constraint=True,
        name=name,
        native_enum=False,
        length=length,
        values_callable=lambda e: [m.value for m in e],
    )


class RevokeReason(StrEnum):
    MEMBER = "member"
    AWARD_WITHDRAWN = "award_withdrawn"
    ACCOUNT_INACTIVE = "account_inactive"
    NOTHING_VALID = "nothing_valid"
    ADMIN = "admin"
    # SEC6C-L1: the card could not be drawn after ``render_max_attempts`` tries.
    RENDER_FAILED = "render_failed"


class ItemKind(StrEnum):
    DEED_COUNT = "deed_count"
    TIER = "tier"
    BADGE = "badge"
    TITLE = "title"


# Kinds that point at one award row (``ref_id``).
REF_KINDS = frozenset({ItemKind.BADGE, ItemKind.TITLE})


class ShowcaseShare(Base):
    __tablename__ = "showcase_shares"
    __table_args__ = (
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)", name="revoked_has_reason"
        ),
        CheckConstraint(
            "revoked_by IS NULL OR revoked_at IS NOT NULL", name="revoked_by_only_if_revoked"
        ),
        CheckConstraint(
            "images_held_at IS NULL OR revoked_at IS NOT NULL", name="held_only_if_revoked"
        ),
        CheckConstraint(
            "images_purged_at IS NULL OR images_held_at IS NOT NULL", name="purged_only_if_held"
        ),
        CheckConstraint("card_version >= 0", name="card_version_non_negative"),
        CheckConstraint(
            "(card_version = 0) = (rendered_state IS NULL)", name="rendered_state_iff_version"
        ),
        CheckConstraint("view_count >= 0", name="view_count_non_negative"),
        CheckConstraint(
            "render_attempts >= 0 AND hold_attempts >= 0 AND purge_attempts >= 0",
            name="attempts_non_negative",
        ),
        Index("ix_showcase_shares_user_created", "user_id", text("created_at DESC")),
        Index(
            "ix_showcase_shares_render_due",
            "render_requested_at",
            postgresql_where=text("revoked_at IS NULL AND render_requested_at IS NOT NULL"),
        ),
        Index(
            "ix_showcase_shares_hold_due",
            "revoked_at",
            postgresql_where=text("revoked_at IS NOT NULL AND images_held_at IS NULL"),
        ),
        Index(
            "ix_showcase_shares_purge_due",
            "images_held_at",
            postgresql_where=text("images_held_at IS NOT NULL AND images_purged_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    # D130: random, URL-safe, unique; never the handle.
    code: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # DPDP: when the member ticked the consent on "Create share".
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[RevokeReason | None] = mapped_column(
        _enum(RevokeReason, "showcase_revoke_reason")
    )
    # The admin who switched it off (no foreign key, like audit actors).
    revoked_by: Mapped[uuid.UUID | None]
    images_held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    images_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    show_name: Mapped[bool] = mapped_column(Boolean)
    show_avatar: Mapped[bool] = mapped_column(Boolean)
    show_city: Mapped[bool] = mapped_column(Boolean)
    show_area: Mapped[bool] = mapped_column(Boolean)
    show_profile_link: Mapped[bool] = mapped_column(Boolean)
    card_version: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    rendered_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    render_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    view_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Backoff for the background work (SEC6C-M1, L1, L2): failures so far and when to try again.
    render_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    render_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hold_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    hold_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purge_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    purge_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ShowcaseShareItem(Base):
    __tablename__ = "showcase_share_items"
    __table_args__ = (
        PrimaryKeyConstraint("share_id", "position", name="pk_showcase_share_items"),
        CheckConstraint("position >= 0", name="position_non_negative"),
        CheckConstraint(
            "(kind IN ('badge', 'title')) = (ref_id IS NOT NULL)", name="ref_iff_award"
        ),
        Index(
            "uq_showcase_share_items_kind",
            "share_id",
            "kind",
            unique=True,
            postgresql_where=text("ref_id IS NULL"),
        ),
        Index(
            "uq_showcase_share_items_ref",
            "share_id",
            "ref_id",
            unique=True,
            postgresql_where=text("ref_id IS NOT NULL"),
        ),
    )

    share_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("showcase_shares.id", ondelete="RESTRICT")
    )
    position: Mapped[int] = mapped_column(SmallInteger)
    kind: Mapped[ItemKind] = mapped_column(_enum(ItemKind, "showcase_item_kind"))
    # The badge (``user_badges.id``) or title (``hero_titles.id``).
    ref_id: Mapped[uuid.UUID | None]
    # Count, tier slug, badge slug or title place, at share time.
    value_at_share: Mapped[str] = mapped_column(String(200))
