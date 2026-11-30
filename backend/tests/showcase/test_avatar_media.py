"""The opted-in profile picture through the real media pipeline (Q101, D129): the card is drawn
from the member's live avatar variant read through ``media.service``; removing the picture makes
the old card unavailable at once and the next render uses initials."""

import io
from datetime import UTC, datetime

from httpx import AsyncClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import MemoryStorage
from app.modules.media import _keys
from app.modules.media.models import PhotoPurpose, PhotoStatus
from app.modules.media.service import live_avatar_image, live_avatar_ref
from app.modules.showcase import _render, _shares
from app.modules.showcase._limits import load_showcase
from tests.deeds.helpers import make_member
from tests.media import images
from tests.media.helpers import fetch, process_all, publish_media, uploaded_photo
from tests.showcase.helpers import create, render, share_row

RED = (220, 20, 20)
FULL = {"x": 0.0, "y": 0.0, "size": 1.0}


def _reddish(pixel: object) -> bool:
    assert isinstance(pixel, tuple)
    r, g, b = pixel
    return bool(r > 180 and g < 70 and b < 70)


async def test_card_uses_the_live_avatar_and_drops_it_when_removed(
    client: AsyncClient, session: AsyncSession, storage: MemoryStorage
) -> None:
    me = await make_member(session)
    photo = await uploaded_photo(
        session,
        storage,
        me,
        data=images.to_bytes(Image.new("RGB", (600, 600), RED), "JPEG"),
        purpose=PhotoPurpose.AVATAR,
    )
    resp = await client.put(
        "/api/media/me/avatar", json={"photo_id": str(photo.id), "crop": FULL}, headers=me.headers
    )
    assert resp.status_code == 202, resp.text
    await process_all(session, storage)
    assert (await fetch(session, photo.id)).status == PhotoStatus.READY
    ref = _keys.avatar_ref(photo.id, 1)
    assert await live_avatar_ref(session, me.user_id) == ref
    found = await live_avatar_image(session, me.user_id, storage=storage)
    assert found is not None and found[0] == ref and found[1][:4] == b"RIFF"

    share = await create(client, me, [{"kind": "tier"}], show_avatar=True)
    await render(session, storage)
    png = (await client.get(f"/s/{share['code']}/card.png?v=1")).content
    with Image.open(io.BytesIO(png)) as img:
        assert _reddish(img.convert("RGB").getpixel((88 + 74, 150 + 74)))
    # The page itself never links the picture.
    page = (await client.get(f"/s/{share['code']}")).text
    assert "avatar" not in page and str(photo.id) not in page

    # Pictures switched off in media: hidden from cards at once.
    await publish_media(session, avatars_enabled=False)
    await session.commit()
    assert await live_avatar_ref(session, me.user_id) is None
    assert (await client.get(f"/s/{share['code']}/card.png?v=1")).content == (
        _render.neutral_image("og")
    )
    # No event for the switch: the sweep notices and asks for a render.
    _, config = await load_showcase(session)
    await _shares.recheck_batch(session, config, datetime.now(UTC), None, 1000)
    await render(session, storage)
    row = await share_row(session, share["id"])
    assert row.card_version == 2 and row.rendered_state is not None
    assert row.rendered_state["avatar_ref"] is None
    png = (await client.get(f"/s/{share['code']}/card.png?v=2")).content
    with Image.open(io.BytesIO(png)) as img:
        assert not _reddish(img.convert("RGB").getpixel((88 + 74, 150 + 74)))
