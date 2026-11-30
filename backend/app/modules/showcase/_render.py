"""Share card images drawn with Pillow (D129, Q101, Q110).

Two sizes: ``og`` (1200 x 627, the LinkedIn preview) and ``square`` (1080 x 1080, "Download
image"), plus a neutral Good Deeds image for switched-off, unknown or unavailable shares. A card
shows the name, the opted-in profile picture (or initials on the member's app colour), the chosen
items and the Good Deeds branding: never points, ranks, deed photos or deed places.

Everything here is pure and CPU-bound; callers run it with ``asyncio.to_thread``.
"""

import io
import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from PIL import Image, ImageDraw, ImageOps

from app.modules.showcase import _fonts
from app.modules.showcase._content import TONES, CardContent, initials

Size = Literal["og", "square"]
SIZES: dict[Size, tuple[int, int]] = {"og": (1200, 627), "square": (1080, 1080)}
PREVIEW_WIDTH = 600

BRAND_50 = "#eef2fe"
BRAND_600 = "#4b6ce8"
BRAND_700 = "#3659e3"
EMERALD = "#10b981"
INK = "#0f172a"
MUTED = "#475569"
SOFT = "#64748b"
WHITE = "#ffffff"
ELLIPSIS = "…"
FOOTER = "Each good deed was confirmed in person by someone else."
NEUTRAL_LINE = "Kindness, witnessed by the community."


@dataclass(frozen=True)
class _Pen:
    draw: ImageDraw.ImageDraw

    def width(self, text: str, weight: _fonts.Weight, size: int) -> float:
        return sum(
            _fonts.font(script, weight, size).getlength(piece)
            for script, piece in _fonts.runs(text)
        )

    def fit(self, text: str, weight: _fonts.Weight, size: int, max_width: float) -> str:
        """``text``, cut with an ellipsis so it fits ``max_width``."""
        if self.width(text, weight, size) <= max_width:
            return text
        chars = list(text)
        while chars and self.width("".join(chars).rstrip() + ELLIPSIS, weight, size) > max_width:
            chars.pop()
        return "".join(chars).rstrip() + ELLIPSIS

    def text(
        self,
        xy: tuple[float, float],
        text: str,
        weight: _fonts.Weight,
        size: int,
        fill: str,
        *,
        centre_width: float | None = None,
    ) -> None:
        """Draw ``text`` on the baseline ``xy[1]``, run by run with the font of each script.
        With ``centre_width``, centred in the span starting at ``xy[0]``."""
        x, y = xy
        if centre_width is not None:
            x += (centre_width - self.width(text, weight, size)) / 2
        for script, piece in _fonts.runs(text):
            face = _fonts.font(script, weight, size)
            self.draw.text((x, y), piece, font=face, fill=fill, anchor="ls")
            x += face.getlength(piece)

    def largest(
        self, text: str, weight: _fonts.Weight, sizes: Sequence[int], max_width: float
    ) -> tuple[str, int]:
        """The largest size at which ``text`` fits, else the smallest size with an ellipsis."""
        for size in sizes:
            if self.width(text, weight, size) <= max_width:
                return text, size
        return self.fit(text, weight, sizes[-1], max_width), sizes[-1]


def _base(size: Size) -> tuple[Image.Image, _Pen]:
    w, h = SIZES[size]
    image = Image.new("RGB", (w, h), BRAND_50)
    draw = ImageDraw.Draw(image)
    margin = 36
    draw.rounded_rectangle((margin, margin, w - margin, h - margin), radius=32, fill=WHITE)
    return image, _Pen(draw)


# --------------------------------------------------- the brand mark

Point = tuple[float, float]
MARK_SUPERSAMPLE = 4


def _cubic(p0: Point, p1: Point, p2: Point, p3: Point, steps: int = 24) -> list[Point]:
    out: list[Point] = []
    for i in range(1, steps + 1):
        t = i / steps
        u = 1 - t
        out.append(
            (
                u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1],
            )
        )
    return out


def _arc(start: Point, end: Point, radius: float, steps: int = 24) -> list[Point]:
    """An SVG circular arc (large-arc 0, sweep 1) from ``start`` to ``end``."""
    (x1, y1), (x2, y2) = start, end
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    dx, dy = x2 - x1, y2 - y1
    half = math.hypot(dx, dy) / 2
    h = math.sqrt(max(radius * radius - half * half, 0.0))
    # Small arc with sweep 1 (clockwise on screen): the centre is on the right of the chord.
    nx, ny = -dy / (2 * half), dx / (2 * half)
    cx, cy = mx + nx * h, my + ny * h
    a0 = math.atan2(y1 - cy, x1 - cx)
    a1 = math.atan2(y2 - cy, x2 - cx)
    while a1 <= a0:
        a1 += 2 * math.pi
    return [
        (
            cx + radius * math.cos(a0 + (a1 - a0) * i / steps),
            cy + radius * math.sin(a0 + (a1 - a0) * i / steps),
        )
        for i in range(1, steps + 1)
    ]


def _heart() -> list[Point]:
    """The app's LogoMark heart (``frontend/src/components/ui.tsx``, viewBox 32 x 32):
    ``M16 24.5s-7.5-4.6-7.5-10A4.3 4.3 0 0 1 16 11.7a4.3 4.3 0 0 1 7.5 2.8c0 5.4-7.5 10-7.5
    10z``."""
    start = (16.0, 24.5)
    points = [start]
    points += _cubic(start, start, (8.5, 19.9), (8.5, 14.5))
    points += _arc((8.5, 14.5), (16.0, 11.7), 4.3)
    points += _arc((16.0, 11.7), (23.5, 14.5), 4.3)
    points += _cubic((23.5, 14.5), (23.5, 19.9), (16.0, 24.5), start)
    return points


@lru_cache(maxsize=8)
def _mark(size: int) -> Image.Image:
    """The Good Deeds mark at ``size`` px: a white heart in a blue rounded square (RGBA)."""
    big = size * MARK_SUPERSAMPLE
    k = big / 32
    tile = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(tile)
    draw.rounded_rectangle((0, 0, big - 1, big - 1), radius=round(8 * k), fill=BRAND_700)
    draw.polygon([(x * k, y * k) for x, y in _heart()], fill=WHITE)
    return tile.resize((size, size), Image.Resampling.LANCZOS)


def _wordmark(image: Image.Image, pen: _Pen, x: float, y: float, scale: float = 1.0) -> None:
    """The mark and "Good Deeds" on the baseline ``y``."""
    size = round(36 * scale)
    mark = _mark(size)
    top = round(y - size + 6 * scale)
    image.paste(mark, (round(x), top), mark)
    pen.text((x + size + 12 * scale, y), "Good Deeds", "bold", round(32 * scale), BRAND_700)


def _circle_mask(diameter: int) -> Image.Image:
    big = diameter * 4
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
    return mask.resize((diameter, diameter), Image.Resampling.LANCZOS)


def _avatar_image(data: bytes, diameter: int) -> Image.Image | None:
    try:
        with Image.open(io.BytesIO(data)) as raw:
            if raw.width * raw.height > 4096 * 4096:
                return None
            picture = ImageOps.exif_transpose(raw).convert("RGB")
    except Exception:
        return None
    return ImageOps.fit(picture, (diameter, diameter), Image.Resampling.LANCZOS)


def _avatar(
    image: Image.Image,
    pen: _Pen,
    content: CardContent,
    avatar: bytes | None,
    xy: tuple[int, int],
    diameter: int,
) -> None:
    picture = _avatar_image(avatar, diameter) if avatar else None
    if picture is not None:
        image.paste(picture, xy, _circle_mask(diameter))
        return
    background, ink = TONES[content.tone % len(TONES)]
    x, y = xy
    pen.draw.ellipse((x, y, x + diameter, y + diameter), fill=background)
    letters = initials(content.name) if content.name else ""
    if not letters:
        # No name on the card: the Good Deeds mark instead of initials.
        r = diameter // 5
        cx, cy = x + diameter // 2, y + diameter // 2
        pen.draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=ink)
        return
    size = int(diameter * 0.38)
    pen.text((x, y + diameter / 2 + size * 0.36), letters, "bold", size, ink, centre_width=diameter)


def _lines(content: CardContent, room: int) -> list[str]:
    labels = [i.label for i in content.items]
    if len(labels) <= room:
        return labels
    shown = labels[: room - 1]
    return [*shown, f"and {len(labels) - len(shown)} more on the page"]


def _bullet(pen: _Pen, x: float, baseline: float, size: int) -> None:
    r = size * 0.22
    cy = baseline - size * 0.36
    pen.draw.ellipse((x, cy - r, x + 2 * r, cy + r), fill=EMERALD)


def _og(content: CardContent, avatar: bytes | None) -> Image.Image:
    image, pen = _base("og")
    w, _ = SIZES["og"]
    left, right = 88, w - 88
    _wordmark(image, pen, left, 108)
    tag = "Recognised for kindness"
    pen.text((right - pen.width(tag, "semibold", 22), 104), tag, "semibold", 22, SOFT)
    diameter = 148
    _avatar(image, pen, content, avatar, (left, 150), diameter)
    text_left = left + diameter + 36
    name, size = pen.largest(content.display_name, "bold", (54, 48, 42, 36), right - text_left)
    has_place = content.place is not None
    pen.text((text_left, 222 if has_place else 238), name, "bold", size, INK)
    if content.place:
        place = pen.fit(content.place, "regular", 26, right - text_left)
        pen.text((text_left, 268), place, "regular", 26, MUTED)
    y = 370
    for line in _lines(content, 4):
        _bullet(pen, left, y, 28)
        pen.text(
            (left + 30, y), pen.fit(line, "semibold", 28, right - left - 30), "semibold", 28, INK
        )
        y += 46
    pen.text((left, 556), FOOTER, "regular", 20, SOFT)
    return image


def _square(content: CardContent, avatar: bytes | None) -> Image.Image:
    image, pen = _base("square")
    w, _ = SIZES["square"]
    left, right = 96, w - 96
    span = right - left
    _wordmark(image, pen, left, 128)
    diameter = 220
    _avatar(image, pen, content, avatar, ((w - diameter) // 2, 190), diameter)
    name, size = pen.largest(content.display_name, "bold", (60, 52, 44, 38), span)
    pen.text((left, 490), name, "bold", size, INK, centre_width=span)
    if content.place:
        place = pen.fit(content.place, "regular", 30, span)
        pen.text((left, 542), place, "regular", 30, MUTED, centre_width=span)
    pen.text((left, 600), "Recognised for kindness", "semibold", 26, SOFT, centre_width=span)
    y = 680
    for line in _lines(content, 5):
        _bullet(pen, left, y, 32)
        pen.text((left + 34, y), pen.fit(line, "semibold", 32, span - 34), "semibold", 32, INK)
        y += 54
    pen.text((left, 990), FOOTER, "regular", 22, SOFT, centre_width=span)
    return image


def _png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_card(content: CardContent, avatar: bytes | None, size: Size) -> bytes:
    """The card as PNG bytes."""
    image = _og(content, avatar) if size == "og" else _square(content, avatar)
    return _png(image)


def render_preview(content: CardContent, avatar: bytes | None) -> bytes:
    """A small PNG of the ``og`` card for the in-app preview (S2); never stored."""
    image = _og(content, avatar)
    w, h = SIZES["og"]
    small = image.resize((PREVIEW_WIDTH, round(h * PREVIEW_WIDTH / w)), Image.Resampling.LANCZOS)
    return _png(small)


@lru_cache(maxsize=2)
def neutral_image(size: Size = "og") -> bytes:
    """The neutral Good Deeds image: the same bytes for every unavailable share (D135)."""
    image, pen = _base(size)
    w, h = SIZES[size]
    scale = 1.6
    mark = round(36 * scale) + 12 * scale + pen.width("Good Deeds", "bold", round(32 * scale))
    _wordmark(image, pen, (w - mark) / 2, h / 2, scale)
    pen.text((0, h / 2 + 64), NEUTRAL_LINE, "regular", 28, MUTED, centre_width=w)
    return _png(image)
