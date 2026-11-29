"""Request and response shapes of the showcase API (docs/M6C-DESIGN.md §5). No shape carries
points or ranks (Q102), and public shapes never carry ids of awards or the owner."""

import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

ItemKindIn = Literal["deed_count", "tier", "badge", "title"]
ShareStatus = Literal["rendering", "live", "changed", "switched_off"]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ItemIn(_In):
    kind: ItemKindIn
    # Required for ``badge`` (its id from S1) and ``title``; must be absent otherwise.
    id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _ref(self) -> Self:
        needs_id = self.kind in ("badge", "title")
        if needs_id != (self.id is not None):
            raise ValueError("badge and title items need an id; other items take none")
        return self


class Selection(_In):
    """S2 body: the chosen items and what about the member to show (§3.2 defaults)."""

    items: list[ItemIn] = Field(min_length=1, max_length=50)
    show_name: bool = True
    show_avatar: bool = False
    show_city: bool = False
    show_area: bool = False
    show_profile_link: bool = True


class ShareCreate(Selection):
    """S3 body. ``consent`` must be true. ``post_text`` is optional and never stored (only its
    keyed hash)."""

    consent: bool
    post_text: str | None = Field(default=None, max_length=3000)


class AdminRevokeIn(_In):
    note: str = Field(min_length=5, max_length=500)


# --------------------------------------------------- S1


class TierOption(BaseModel):
    slug: str
    label: str
    # How it reads on the card, e.g. "Sprout tier".
    card_label: str


class BadgeOption(BaseModel):
    id: uuid.UUID
    slug: str
    label: str
    description: str
    card_label: str


class TitleOption(BaseModel):
    id: uuid.UUID
    label: str
    period_month: str
    region_name: str
    level: str


class ProfileOption(BaseModel):
    handle: str
    display_name: str
    city: str | None
    area: str | None


class OptionsOut(BaseModel):
    enabled: bool
    # Counted verified deeds; the item is offered only when this is at least 1.
    verified_deeds: int
    verified_deeds_label: str | None
    tier: TierOption
    badges: list[BadgeOption]
    titles: list[TitleOption]
    has_avatar: bool
    allow_avatar: bool
    profile: ProfileOption
    max_items: int
    max_active_shares: int
    active_shares: int


# --------------------------------------------------- S2 and shared parts


class Explanation(BaseModel):
    """D136: one "What this means" line."""

    term: str
    text: str


class CardItemOut(BaseModel):
    kind: ItemKindIn
    label: str


class PreviewOut(BaseModel):
    title: str
    description: str
    # PNG data URL, 600 x 314 (the 1200 x 627 card scaled down); not stored.
    image: str
    image_width: int
    image_height: int
    items: list[CardItemOut]
    explanations: list[Explanation]
    # Q105: humble, grateful, inviting; ``{link}`` stands for the share URL until it exists.
    suggested_texts: dict[str, str]


# --------------------------------------------------- S3, S4, S5


class ShareOut(BaseModel):
    id: uuid.UUID
    code: str
    url: str
    status: ShareStatus
    created_at: datetime
    revoked_at: datetime | None
    # True when the member switched it off themselves (no other reason is given, Q93).
    switched_off_by_you: bool
    items: list[CardItemOut]
    show_name: bool
    show_avatar: bool
    show_city: bool
    show_area: bool
    show_profile_link: bool
    # Owner only (Q106).
    view_count: int
    last_viewed_at: datetime | None
    # Absolute URLs of the 1200 x 627 and 1080 x 1080 cards; None until rendered or after a
    # switch-off.
    image_url: str | None
    square_image_url: str | None


class ShareCreated(ShareOut):
    explanations: list[Explanation]
    suggested_texts: dict[str, str]
    linkedin_share_url: str


class ShareList(BaseModel):
    shares: list[ShareOut]
    max_active_shares: int


# --------------------------------------------------- admin


class AdminShareOut(BaseModel):
    id: uuid.UUID
    code: str
    url: str
    user_handle: str
    created_at: datetime
    revoked_at: datetime | None
    revoked_reason: str | None
    items: list[CardItemOut]
    view_count: int
    images_held_at: datetime | None
    images_purged_at: datetime | None


class AdminShareList(BaseModel):
    shares: list[AdminShareOut]
