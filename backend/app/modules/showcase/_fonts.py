"""Bundled fonts for share cards and picking one per text run by script (D129, Q110).

Card wording is English in Inter. Names, cities and areas may be written in Indian scripts, so
each run of text in Devanagari, Bengali, Gujarati, Tamil, Telugu, Kannada or Malayalam is drawn
with the matching Noto Sans font; everything else falls back to Inter. All fonts are under the SIL
Open Font Licence (``fonts/OFL-Inter.txt``, ``fonts/OFL-NotoSans.txt``).

Complex-script shaping (conjuncts, vowel signs) needs Pillow's Raqm layout, which loads
FriBiDi at runtime; the backend image installs it. Without it Pillow falls back to basic layout,
which draws every glyph but may not join them correctly.
"""

import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Literal

from PIL import ImageFont, features

FONT_DIR = Path(__file__).resolve().parent / "fonts"

Weight = Literal["regular", "semibold", "bold"]
Script = Literal[
    "latin", "devanagari", "bengali", "gujarati", "tamil", "telugu", "kannada", "malayalam"
]

_INTER: dict[Weight, str] = {
    "regular": "Inter-Regular.ttf",
    "semibold": "Inter-SemiBold.ttf",
    "bold": "Inter-Bold.ttf",
}
_NOTO_NAME: dict[Script, str] = {
    "devanagari": "Devanagari",
    "bengali": "Bengali",
    "gujarati": "Gujarati",
    "tamil": "Tamil",
    "telugu": "Telugu",
    "kannada": "Kannada",
    "malayalam": "Malayalam",
}
# Unicode blocks (inclusive) per script.
_RANGES: tuple[tuple[int, int, Script], ...] = (
    (0x0900, 0x097F, "devanagari"),
    (0xA8E0, 0xA8FF, "devanagari"),
    (0x0980, 0x09FF, "bengali"),
    (0x0A80, 0x0AFF, "gujarati"),
    (0x0B80, 0x0BFF, "tamil"),
    (0x0C00, 0x0C7F, "telugu"),
    (0x0C80, 0x0CFF, "kannada"),
    (0x0D00, 0x0D7F, "malayalam"),
)
# Joiners and the like stay with the run they are in.
_NEUTRAL = frozenset({0x200C, 0x200D, 0x25CC})


def script_of(char: str) -> Script | None:
    """The Indian script a character belongs to, "latin" for a letter of anything else, and None
    for characters that belong to whatever run they are in (spaces, digits, punctuation)."""
    code = ord(char)
    for low, high, script in _RANGES:
        if low <= code <= high:
            return script
    if code in _NEUTRAL or not char.isalpha():
        return None
    return "latin"


def single_line(text: str) -> str:
    """Card text is one line: whitespace controls (newline, tab, ...) become spaces and other
    control characters are dropped. Raqm's layout fails on control characters, which would
    crash the render job for a name containing one."""
    return "".join(
        " " if char.isspace() else char
        for char in text
        if char.isspace() or unicodedata.category(char) != "Cc"
    )


def runs(text: str) -> list[tuple[Script, str]]:
    """Split ``text`` into ``(script, piece)`` runs, after :func:`single_line`. Neutral
    characters join the run before them (or the first run, at the start)."""
    out: list[tuple[Script, str]] = []
    pending = ""
    for char in single_line(text):
        script = script_of(char)
        if script is None:
            if out:
                out[-1] = (out[-1][0], out[-1][1] + char)
            else:
                pending += char
            continue
        if out and out[-1][0] == script:
            out[-1] = (script, out[-1][1] + char)
        else:
            out.append((script, pending + char))
            pending = ""
    if pending:
        out.append(("latin", pending))
    return out


def layout_engine() -> ImageFont.Layout:
    return ImageFont.Layout.RAQM if features.check("raqm") else ImageFont.Layout.BASIC


def font_file(script: Script, weight: Weight) -> Path:
    if script == "latin":
        return FONT_DIR / _INTER[weight]
    noto_weight = "Regular" if weight == "regular" else "Bold"
    return FONT_DIR / f"NotoSans{_NOTO_NAME[script]}-{noto_weight}.ttf"


@lru_cache(maxsize=128)
def font(script: Script, weight: Weight, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(font_file(script, weight)), size, layout_engine=layout_engine())
