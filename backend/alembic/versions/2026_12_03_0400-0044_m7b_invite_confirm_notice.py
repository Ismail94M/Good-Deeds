"""m7b invite-confirm notification kind

M7B (docs/M7B-DESIGN.md): add the ``invite_confirm`` notification kind (category ``about_you``) for
the "someone joined through your QR — confirm?" prompt. Updates the ``notification_kind`` and
``kind_category`` check constraints on ``notifications``.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-03 04:00:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0044"
down_revision: str | Sequence[str] | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Kind -> category, kept in step with notifications/models.py:KIND_CATEGORY.
KIND_CATEGORY_NEW: dict[str, list[str]] = {
    "about_you": ["recognised", "deed_verified", "invite_confirm"],
    "network": ["network"],
    "activity": ["like", "comment", "reply", "follow"],
    "account": [
        "badge_awarded",
        "title_awarded",
        "photo_removed",
        "photo_kept",
        "photo_removed_by_doer",
        "comment_removed",
        "avatar_removed",
        "password_changed",
    ],
    "reviews": ["review_update"],
}
KIND_CATEGORY_OLD = {
    **KIND_CATEGORY_NEW,
    "about_you": ["recognised", "deed_verified"],
}


def _sql_list(values: list[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _kind_check(mapping: dict[str, list[str]]) -> str:
    kinds = [k for kinds in mapping.values() for k in kinds]
    return f"kind IN ({_sql_list(sorted(kinds))})"


def _kind_category_check(mapping: dict[str, list[str]]) -> str:
    return " OR ".join(
        f"(category = '{c}' AND kind IN ({_sql_list(kinds)}))" for c, kinds in mapping.items()
    )


def _apply(mapping: dict[str, list[str]]) -> None:
    op.drop_constraint("notification_kind", "notifications", type_="check")
    op.create_check_constraint("notification_kind", "notifications", _kind_check(mapping))
    op.drop_constraint("kind_category", "notifications", type_="check")
    op.create_check_constraint("kind_category", "notifications", _kind_category_check(mapping))


def upgrade() -> None:
    _apply(KIND_CATEGORY_NEW)


def downgrade() -> None:
    _apply(KIND_CATEGORY_OLD)
