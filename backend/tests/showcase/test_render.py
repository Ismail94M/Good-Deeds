"""The card renderer (D129, Q101, Q110; §10 "Renderer"): both sizes, stable output, long names,
Indian scripts drawn with the bundled Noto fonts, initials when there is no picture."""

import hashlib
import io

import pytest
from PIL import Image, ImageDraw, features

from app.modules.showcase import _fonts, _render
from app.modules.showcase._content import TONES, CardContent, Item, initials, tone_for

ITEMS = (
    Item("deed_count", None, "23", "23 verified good deeds"),
    Item("tier", None, "sprout", "Sprout tier"),
    Item("title", "t", "hero", "Kindness Hero · Koramangala · October 2026"),
    Item("badge", "b", "kind_5", "5 deeds badge"),
    Item("badge", "c", "first", "First recognition badge"),
)


def _card(name: str | None = "Ahmed Khan", **changes: object) -> CardContent:
    values: dict[str, object] = {
        "name": name,
        "tone": 1,
        "avatar_ref": None,
        "city": "Bangalore",
        "area": "Koramangala",
        "handle": "ahmed",
        "items": ITEMS,
    }
    values.update(changes)
    return CardContent(**values)  # type: ignore[arg-type]


def _open(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


@pytest.mark.parametrize(("size", "dims"), [("og", (1200, 627)), ("square", (1080, 1080))])
def test_both_sizes_render_as_png(size: _render.Size, dims: tuple[int, int]) -> None:
    data = _render.render_card(_card(), None, size)
    image = _open(data)
    assert image.format == "PNG" and image.size == dims
    # Well under LinkedIn's 5 MB.
    assert len(data) < 1_000_000


def test_rendering_is_deterministic() -> None:
    """A golden check without stored files: the same content gives the same bytes, and any
    change in content changes them."""
    first = _render.render_card(_card(), None, "og")
    assert (
        hashlib.sha256(first).digest()
        == hashlib.sha256(_render.render_card(_card(), None, "og")).digest()
    )
    assert _render.render_card(_card("Someone Else"), None, "og") != first


def test_neutral_image_is_static_and_carries_no_content() -> None:
    og = _open(_render.neutral_image("og"))
    square = _open(_render.neutral_image("square"))
    assert og.size == (1200, 627) and square.size == (1080, 1080)
    assert _render.neutral_image("og") is _render.neutral_image("og")


def test_long_names_are_cut_with_an_ellipsis() -> None:
    pen = _render._Pen(ImageDraw.Draw(Image.new("RGB", (10, 10))))
    long = "Bartholomew Alexander Fitzgerald-Montgomery " * 4
    text, size = pen.largest(long, "bold", (54, 48, 42, 36), 800)
    assert text.endswith("…") and size == 36
    assert pen.width(text, "bold", size) <= 800
    _open(_render.render_card(_card(long), None, "og"))
    _open(_render.render_card(_card(long), None, "square"))


@pytest.mark.parametrize(
    ("name", "script"),
    [
        ("प्रिया शर्मा", "devanagari"),
        ("ಕಾವ್ಯಾ", "kannada"),
        ("கார்த்திக்", "tamil"),
        ("శ్రీనివాస్", "telugu"),
        ("അനു", "malayalam"),
        ("অমিত", "bengali"),
        ("ધ્રુવ", "gujarati"),
    ],
)
def test_indian_scripts_use_the_bundled_noto_font(name: str, script: str) -> None:
    runs = _fonts.runs(name)
    assert {s for s, _ in runs} == {script}
    path = _fonts.font_file(runs[0][0], "bold")
    assert path.name.startswith("NotoSans") and path.exists()
    face = _fonts.font(runs[0][0], "bold", 40)
    # The font really has the glyphs: no "missing glyph" boxes (glyph id 0).
    for char in name:
        if char.strip():
            assert face.getmask(char).getbbox() is not None or not char.isprintable()
    _open(_render.render_card(_card(name), None, "og"))


def test_mixed_scripts_split_into_runs_and_latin_falls_back_to_inter() -> None:
    runs = _fonts.runs("Priya प्रिया 2026")
    assert [s for s, _ in runs] == ["latin", "devanagari"]
    assert "".join(p for _, p in runs) == "Priya प्रिया 2026"
    assert _fonts.font_file("latin", "semibold").name == "Inter-SemiBold.ttf"


def test_every_bundled_font_has_its_licence() -> None:
    files = {p.name for p in _fonts.FONT_DIR.iterdir()}
    assert {"OFL-Inter.txt", "OFL-NotoSans.txt"} <= files
    assert {"Inter-Regular.ttf", "Inter-SemiBold.ttf", "Inter-Bold.ttf"} <= files
    for script in ("Devanagari", "Kannada", "Tamil", "Telugu", "Malayalam", "Bengali", "Gujarati"):
        assert f"NotoSans{script}-Regular.ttf" in files
    total = sum(p.stat().st_size for p in _fonts.FONT_DIR.iterdir())
    assert total < 4 * 1024 * 1024


def test_initials_and_tone_match_the_app() -> None:
    assert initials("Ahmed Khan") == "AK"
    assert initials("  priya  ") == "P"
    assert initials("Anil Kumar Reddy") == "AR"
    # toneFor in DefaultAvatar.tsx: sum of char codes mod 997, then mod 5.
    assert tone_for("ab") == (97 + 98) % 5
    assert 0 <= tone_for("someone") < len(TONES)


def test_initials_are_drawn_when_there_is_no_picture() -> None:
    background = TONES[1][0].lstrip("#")
    rgb = tuple(int(background[i : i + 2], 16) for i in (0, 2, 4))
    image = _open(_render.render_card(_card(), None, "og")).convert("RGB")
    # The avatar circle sits at (88, 150), 148 px; its edge area has the tone colour.
    assert image.getpixel((88 + 74, 150 + 10)) == rgb
    no_name = _open(_render.render_card(_card(None), None, "og")).convert("RGB")
    assert no_name.getpixel((88 + 74, 150 + 10)) == rgb


def test_a_broken_avatar_falls_back_to_initials() -> None:
    assert _render.render_card(_card(), b"not an image", "og") == _render.render_card(
        _card(), None, "og"
    )


def test_more_items_than_fit_say_how_many_more() -> None:
    assert _render._lines(_card(), 4)[-1] == "and 2 more on the page"
    assert len(_render._lines(_card(), 5)) == 5


def test_preview_is_small() -> None:
    image = _open(_render.render_preview(_card(), None))
    assert image.size == (600, 314)


def test_the_brand_mark_is_the_app_heart_logo() -> None:
    """A white heart in a blue (brand-700) rounded square, as ``LogoMark`` in the app."""
    mark = _render._mark(64).convert("RGB")
    blue = (0x36, 0x59, 0xE3)
    assert mark.getpixel((8, 32)) == blue  # left of the heart
    assert mark.getpixel((32, 36)) == (255, 255, 255)  # inside the heart
    assert mark.getpixel((32, 54)) == blue  # below its tip
    card = _open(_render.render_card(_card(), None, "og")).convert("RGB")
    assert card.getpixel((88 + 4, 108 - 18)) == blue
    neutral = _open(_render.neutral_image("og")).convert("RGB")
    assert blue in {c for _, c in neutral.getcolors(maxcolors=100_000) or []}


def test_card_text_is_one_line_without_control_characters() -> None:
    # Raqm's layout fails on control characters; a name with one must not crash rendering.
    assert _fonts.single_line("Ahmed\nKhan\tA\r") == "Ahmed Khan A "
    assert _fonts.single_line("a\x00\x07\x1b\x7f\x85b") == "a b"
    assert _fonts.single_line("प्रिया ‍") == "प्रिया ‍"  # joiners are kept
    assert "".join(p for _, p in _fonts.runs("x\x01y")) == "xy"


@pytest.mark.skipif(not features.check("raqm"), reason="needs Raqm (FriBiDi)")
def test_raqm_renders_names_with_control_characters() -> None:
    content = CardContent(
        name="Ahmed\nKhan\x01",
        tone=0,
        avatar_ref=None,
        city="Bengaluru\t",
        area="Indiranagar",
        handle="h",
        items=(Item("deed_count", None, "2", "2 verified good deeds"),),
    )
    for size in ("og", "square"):
        with Image.open(io.BytesIO(_render.render_card(content, None, size))) as img:
            assert img.size == _render.SIZES[size]
