"""Domain events emitted by the showcase module (docs/M6C-DESIGN.md §6).

For audit and analytics only: nothing subscribes, and no notification is sent for a share or
its revocation. Payloads are ids and codes only (never the share code, names or item labels).
"""

import uuid
from typing import Literal

from app.core.events import DomainEvent


class ShowcaseShareCreated(DomainEvent):
    event_type = "showcase.share_created"
    share_id: uuid.UUID
    user_id: uuid.UUID
    item_kinds: list[Literal["deed_count", "tier", "badge", "title"]]
    show_avatar: bool


class ShowcaseShareRevoked(DomainEvent):
    event_type = "showcase.share_revoked"
    share_id: uuid.UUID
    user_id: uuid.UUID
    reason: Literal[
        "member", "award_withdrawn", "account_inactive", "nothing_valid", "admin", "render_failed"
    ]
