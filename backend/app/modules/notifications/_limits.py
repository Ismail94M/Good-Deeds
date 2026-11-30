"""Typed values of the ``notifications`` config namespace (docs/M6-DESIGN.md §2.5, D107 to D115).

Every key is required and has no default: the ``config_versions`` rows (seeded as
``notifications`` v1 by migration 0030; migration 0034 adds ``replies.max_recipients_per_comment``)
are the only source of these values. Change them by publishing a new version.
"""

from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.runtime_config import RuntimeConfig, load
from app.modules.notifications.models import (
    EMAIL_ALWAYS_ON,
    EMAIL_KIND_CATEGORY,
    EmailCategory,
    NotificationCategory,
    NotificationKind,
)

# Rate specs are "<count>/<seconds>".
RATE_SPEC = r"^[1-9][0-9]*/[1-9][0-9]*$"
# The categories that can never be switched off (D107, D113).
ALWAYS_ON = frozenset({NotificationCategory.ACCOUNT, NotificationCategory.REVIEWS})
# The in-app kinds that may email, by email category (opt-out set only; account_safety always
# emails and is not chosen per-config). D141/D149.
EMAIL_OPT_OUT_KINDS = frozenset(
    k.value for k, c in EMAIL_KIND_CATEGORY.items() if c not in EMAIL_ALWAYS_ON
)

ReviewKind = Literal[
    "explanation_requested",
    "explanation_reminder",
    "decision_notice",
    "appeal_decided",
    "review_closed",
]
# Q89: who hears about a verified deed of someone they are connected to.
Audience = Literal["followers_of_actor", "mutual", "followers_of_actor_or_followed_by"]
# ``notification_daily_counts.count`` is a smallint.
_MAX_DAILY = 32767


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CategoryRule(_Frozen):
    """Whether a category is on for people who never chose, and whether they may switch it off."""

    default: bool
    locked: bool

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if self.locked and not self.default:
            raise ValueError("a locked category must be on by default")
        return self


class NetworkRules(_Frozen):
    """D110: the network fan-out of a verified deed."""

    audience: Audience
    roles: tuple[Literal["reporter", "doer"], ...] = Field(min_length=1)
    fanout_batch: int = Field(ge=1, le=10_000)
    max_recipients_per_event: int = Field(ge=1)
    max_fanouts_per_actor_day: int = Field(ge=1)

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if len(set(self.roles)) != len(self.roles):
            raise ValueError("network.roles must not repeat")
        return self


class ReplyRules(_Frozen):
    """D111: "also commented" for earlier commenters of the last ``lookback_days``."""

    enabled: bool
    lookback_days: int = Field(ge=1, le=365)
    # SEC6-M1: earlier commenters told per new comment (the most recent ones first).
    max_recipients_per_comment: int = Field(ge=1, le=5_000)


class DailyCaps(_Frozen):
    """D115: new rows per recipient and IST day. Beyond a cap, groups still grow."""

    activity: int = Field(ge=1, le=_MAX_DAILY)
    network: int = Field(ge=1, le=_MAX_DAILY)


class EmailRules(_Frozen):
    """M6B email delivery (D141/D142/D143/D145/D146/D149). ``kinds`` is the opt-out set that
    emails; account_safety kinds always email regardless. ``categories`` has one rule per email
    category, with account_safety locked (mandatory)."""

    enabled: bool
    # Opt-out in-app kinds that email by default (subset of EMAIL_OPT_OUT_KINDS).
    kinds: tuple[str, ...]
    # One rule per EmailCategory; reuses CategoryRule (default/locked).
    categories: dict[EmailCategory, CategoryRule]
    # Per-recipient emails a day, across categories (D146). smallint-bounded.
    daily_email_cap: int = Field(ge=1, le=_MAX_DAILY)
    send_batch: int = Field(ge=1, le=1000)
    send_max_attempts: int = Field(ge=1, le=20)
    # Delay before attempt n (n-1 indexes; last value repeats for further attempts).
    backoff_seconds: tuple[int, ...] = Field(min_length=1)
    # Suppress an address after this many consecutive hard failures (D145).
    hard_failure_suppress_threshold: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def _valid(self) -> Self:
        missing = set(EmailCategory) - set(self.categories)
        if missing:
            raise ValueError(f"email categories missing: {sorted(c.value for c in missing)}")
        for category in EMAIL_ALWAYS_ON:
            if not self.categories[category].locked:
                raise ValueError(f"email category {category.value!r} must be locked")
        unknown = set(self.kinds) - EMAIL_OPT_OUT_KINDS
        if unknown:
            raise ValueError(f"email.kinds has non-opt-out kinds: {sorted(unknown)}")
        if len(set(self.kinds)) != len(self.kinds):
            raise ValueError("email.kinds must not repeat")
        if any(s < 1 for s in self.backoff_seconds):
            raise ValueError("backoff_seconds must be >= 1")
        return self

    def backoff(self, attempt: int) -> int:
        """Delay in seconds before ``attempt`` (1-based); the last value repeats."""
        i = min(max(attempt, 1), len(self.backoff_seconds)) - 1
        return self.backoff_seconds[i]

    def kind_emails(self, kind: NotificationKind) -> EmailCategory | None:
        """The email category for an in-app kind, or None if it never emails. account_safety
        kinds always email; opt-out kinds email only if listed in ``kinds``."""
        category = EMAIL_KIND_CATEGORY.get(kind)
        if category is None:
            return None
        if category in EMAIL_ALWAYS_ON:
            return category
        return category if kind.value in self.kinds else None


class NotificationsConfig(RuntimeConfig):
    """Config namespace ``notifications`` (categories, grouping, caps, retention, rates)."""

    namespace = "notifications"

    # Day boundaries (per-day groups, daily caps) use this zone.
    timezone: str
    categories: dict[NotificationCategory, CategoryRule]
    # Which ``MemberReviewUpdate`` kinds notify (Q91).
    review_kinds: tuple[ReviewKind, ...]
    network: NetworkRules
    replies: ReplyRules
    daily_caps: DailyCaps
    # M6B email delivery.
    email: EmailRules
    # Names kept per grouped row, newest first (D108).
    actors_kept: int = Field(ge=1, le=10)
    dedupe_days: int = Field(ge=1, le=365)
    retention_days: int = Field(ge=1, le=3650)
    max_mutes: int = Field(ge=1, le=100_000)
    page_size: int = Field(ge=1, le=100)
    unread_poll_seconds: int = Field(ge=10, le=3600)
    rate_read: str = Field(pattern=RATE_SPEC)
    rate_write: str = Field(pattern=RATE_SPEC)

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _valid(self) -> Self:
        missing = set(NotificationCategory) - set(self.categories)
        if missing:
            raise ValueError(f"categories missing: {sorted(c.value for c in missing)}")
        for category in ALWAYS_ON:
            if not self.categories[category].locked:
                raise ValueError(f"category {category.value!r} must be locked")
        if len(set(self.review_kinds)) != len(self.review_kinds):
            raise ValueError("review_kinds must not repeat")
        return self

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def daily_cap(self, category: NotificationCategory) -> int | None:
        """The cap on new rows a day for ``category``, or None (no cap: About you, Account &
        safety, Reviews)."""
        if category == NotificationCategory.ACTIVITY:
            return self.daily_caps.activity
        if category == NotificationCategory.NETWORK:
            return self.daily_caps.network
        return None


async def load_notifications(session: AsyncSession) -> tuple[int, NotificationsConfig]:
    """``(version, config)`` of the active ``notifications`` config. Fails closed if missing."""
    return await load(session, NotificationsConfig)
