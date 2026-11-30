"""Typed values of the ``showcase`` config namespace (docs/M6C-DESIGN.md D134).

Every key is required and has no default: the ``config_versions`` rows (seeded as ``showcase``
v1 by migration 0035) are the only source of these values. Change them by publishing a new
version. Ranks are never shareable (Q102), so there is no rank switch.
"""

from typing import Literal, Self

from pydantic import Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.runtime_config import RuntimeConfig, load

# Rate specs are "<count>/<seconds>".
RATE_SPEC = r"^[1-9][0-9]*/[1-9][0-9]*$"
DAY_SECONDS = 86_400


class ShowcaseConfig(RuntimeConfig):
    """Config namespace ``showcase``."""

    namespace = "showcase"

    # Kill switch: off means no new shares or previews, and every public page is neutral.
    enabled: bool
    max_active_shares: int = Field(ge=1, le=1000)
    # Items on one share (deed count, tier, badges, titles).
    max_items: int = Field(ge=1, le=50)
    rate_create_per_user_day: int = Field(ge=1, le=10_000)
    rate_preview_user: str = Field(pattern=RATE_SPEC)
    rate_read_user: str = Field(pattern=RATE_SPEC)
    # S6 and S7, per client IP (each counted separately).
    rate_page_ip: str = Field(pattern=RATE_SPEC)
    # ``X-Robots-Tag`` and ``<meta name="robots">`` of the public page.
    share_page_robots: Literal["noindex", "noindex, nofollow", "all"]
    # Q101: whether members may opt in to their photo on a card (per share, off by default).
    allow_avatar: bool
    # Q107: days a switched-off share's images stay in held storage before they are purged.
    revoked_image_retention_days: int = Field(ge=0, le=365)
    # Title keys (``leaderboard`` level titles) that may be shared. "Top 3 in ..." is a rank
    # (Q102), so only Kindness Hero titles are listed by default.
    shareable_title_keys: tuple[str, ...]
    # ``Cache-Control: max-age`` of a live card image (S7). At most 5 minutes, so shared caches
    # stop serving a switched-off card soon after the revoke (SEC6C-L8, Q107).
    card_cache_seconds: int = Field(ge=0, le=300)
    # SEC6C-L1: a card that fails this many renders is switched off (``render_failed``).
    render_max_attempts: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if len(set(self.shareable_title_keys)) != len(self.shareable_title_keys):
            raise ValueError("shareable_title_keys must not repeat")
        return self

    @property
    def create_rate(self) -> str:
        return f"{self.rate_create_per_user_day}/{DAY_SECONDS}"


async def load_showcase(session: AsyncSession) -> tuple[int, ShowcaseConfig]:
    """``(version, config)`` of the active ``showcase`` config. Fails closed if missing."""
    return await load(session, ShowcaseConfig)
