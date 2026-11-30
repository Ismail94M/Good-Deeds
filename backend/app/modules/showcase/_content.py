"""What one card shows (D127): the effective state after the live re-check.

``CardContent`` is what the renderer draws and the page prints. Its JSON form is stored as
``showcase_shares.rendered_state`` when a card is rendered, so a view can tell whether the stored
images still show exactly the live state. It never holds points, ranks, deed details or places
other than the member's chosen city/area and the region named by a title.
"""

from dataclasses import asdict, dataclass, field
from typing import Any

# Default-avatar colours, matching the app's DefaultAvatar tones (frontend
# ``features/media/avatar/DefaultAvatar.tsx``): (background, text).
TONES: tuple[tuple[str, str], ...] = (
    ("#dfe6fc", "#2442b8"),  # brand-100 / brand-900
    ("#d1fae5", "#065f46"),  # emerald-100 / emerald-800
    ("#fde68a", "#78350f"),  # amber-200 / amber-900
    ("#fce7f3", "#831843"),  # pink-100 / pink-900
    ("#e0e7ff", "#3730a3"),  # indigo-100 / indigo-800
)


def tone_for(handle: str) -> int:
    """The same colour index as the app's ``toneFor(handle)``."""
    total = 0
    for char in handle:
        total = (total + ord(char[0])) % 997
    return total % len(TONES)


def initials(display_name: str) -> str:
    """Two letters, e.g. AK for Ahmed Khan, like the app's ``initials``."""
    words = display_name.split()
    letters = [words[0], words[-1]] if len(words) > 1 else words
    return "".join(word[0] for word in letters if word).upper()


@dataclass(frozen=True)
class Item:
    kind: str
    # The badge or title id; None for the deed count and the tier.
    ref: str | None
    # The effective value: count, tier slug, badge slug or title key.
    value: str
    label: str


@dataclass(frozen=True)
class CardContent:
    name: str | None
    tone: int
    avatar_ref: str | None
    city: str | None
    area: str | None
    handle: str | None
    items: tuple[Item, ...] = field(default_factory=tuple)

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["items"] = [asdict(i) for i in self.items]
        return data

    @property
    def display_name(self) -> str:
        return self.name or "A Good Deeds member"

    @property
    def place(self) -> str | None:
        parts = [p for p in (self.area, self.city) if p]
        return ", ".join(parts) or None

    @property
    def kinds(self) -> set[str]:
        return {i.kind for i in self.items}
