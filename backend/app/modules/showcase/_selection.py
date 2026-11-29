"""What may be shared, and the live re-check of a share (D127, D136, §9, Q102).

Shareable now: the counted verified-deed count (when at least 1), the public tier, badges not
revoked and Kindness Hero titles (finalised months only, keys in ``shareable_title_keys``). Ranks
and points are never items.

The live re-check (every view, every render, the handlers and the 10-minute sweep) compares each
frozen item with the live value and may only lower or drop it:

- deed count: the smaller of the frozen and live counts; dropped at 0;
- tier: the lower of the frozen and live tiers; dropped if the frozen tier no longer exists;
- badge or title: if it was withdrawn (revoked, or no longer the member's), the whole share is
  switched off with ``award_withdrawn`` (PO Q107: the same policy as a member switching off);
  a title whose key is no longer shareable by config is dropped;
- a suspended or blocked account makes the share neutral while it lasts, without switching it
  off (SEC6C-L4); only account deletion does (``account_inactive``, in the handler);
- a share left with no items is switched off (``nothing_valid``).

Only first places are shareable titles, whatever the config says (SEC6C-L7, Q102).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.modules.deeds import service as deeds
from app.modules.identity import service as identity
from app.modules.media.service import live_avatar_ref
from app.modules.scoring.service import ShareableAwards, shareable_awards
from app.modules.showcase._content import CardContent, Item, tone_for
from app.modules.showcase._limits import ShowcaseConfig
from app.modules.showcase.models import ItemKind, RevokeReason
from app.modules.showcase.schemas import (
    BadgeOption,
    Explanation,
    ItemIn,
    OptionsOut,
    ProfileOption,
    Selection,
    TierOption,
    TitleOption,
)


@dataclass(frozen=True)
class Frozen:
    """One stored item: what the member chose and its value at share time."""

    kind: ItemKind
    ref_id: uuid.UUID | None
    value: str


@dataclass(frozen=True)
class Flags:
    show_name: bool
    show_avatar: bool
    show_city: bool
    show_area: bool
    show_profile_link: bool


@dataclass(frozen=True)
class Live:
    """The re-check result: ``content`` to show, or ``revoke`` (then content is None)."""

    content: CardContent | None
    revoke: RevokeReason | None
    # Some frozen item is lowered or dropped now.
    changed: bool = False
    # The owner's account is suspended or blocked: neutral for now, nothing to change.
    inactive: bool = False


def deed_count_label(n: int) -> str:
    return "1 verified good deed" if n == 1 else f"{n} verified good deeds"


def tier_label(label: str) -> str:
    return f"{label} tier"


def badge_label(label: str) -> str:
    return f"{label} badge"


def not_shareable() -> Conflict:
    return Conflict(
        "One of the chosen items can't be shared any more. Please refresh and choose again.",
        code="item_not_shareable",
    )


def _shareable_titles(
    awards: ShareableAwards, config: ShowcaseConfig
) -> dict[uuid.UUID, tuple[str, str]]:
    keys = set(config.shareable_title_keys)
    return {
        t.id: (t.title_key, t.label) for t in awards.titles if t.title_key in keys and t.place == 1
    }


async def options(
    session: AsyncSession, user_id: uuid.UUID, config: ShowcaseConfig, active_shares: int
) -> OptionsOut:
    """S1: everything the member may share right now."""
    user = await identity.get_user(session, user_id)
    assert user is not None
    awards = await shareable_awards(session, user_id)
    count = await deeds.verified_deed_count(session, user_id)
    keys = set(config.shareable_title_keys)
    return OptionsOut(
        enabled=config.enabled,
        verified_deeds=count,
        verified_deeds_label=deed_count_label(count) if count > 0 else None,
        tier=TierOption(
            slug=awards.tier_slug,
            label=awards.tier_label,
            card_label=tier_label(awards.tier_label),
        ),
        badges=[
            BadgeOption(
                id=b.id,
                slug=b.slug,
                label=b.label,
                description=b.description,
                card_label=badge_label(b.label),
            )
            for b in awards.badges
        ],
        titles=[
            TitleOption(
                id=t.id,
                label=t.label,
                period_month=t.period_month.strftime("%Y-%m"),
                region_name=t.region_name,
                level=t.level_kind,
            )
            for t in awards.titles
            if t.title_key in keys and t.place == 1
        ],
        has_avatar=await live_avatar_ref(session, user_id) is not None,
        allow_avatar=config.allow_avatar,
        profile=ProfileOption(
            handle=user.handle, display_name=user.display_name, city=user.city, area=user.area
        ),
        max_items=config.max_items,
        max_active_shares=config.max_active_shares,
        active_shares=active_shares,
    )


def _check_unique(items: Sequence[ItemIn]) -> None:
    seen: set[tuple[str, uuid.UUID | None]] = set()
    for item in items:
        key = (item.kind, item.id)
        if key in seen:
            raise Conflict("Each item can be chosen once.", code="duplicate_item")
        seen.add(key)


async def freeze(
    session: AsyncSession, user_id: uuid.UUID, selection: Selection, config: ShowcaseConfig
) -> tuple[list[Frozen], Flags]:
    """Validate a selection (S2, S3) against what is shareable now, and the values to store."""
    if len(selection.items) > config.max_items:
        raise Conflict(f"Please choose at most {config.max_items} items.", code="too_many_items")
    _check_unique(selection.items)
    awards = await shareable_awards(session, user_id)
    badges = {b.id: b.slug for b in awards.badges}
    titles = _shareable_titles(awards, config)
    frozen: list[Frozen] = []
    for item in selection.items:
        kind = ItemKind(item.kind)
        if kind == ItemKind.DEED_COUNT:
            count = await deeds.verified_deed_count(session, user_id)
            if count < 1:
                raise not_shareable()
            frozen.append(Frozen(kind, None, str(count)))
        elif kind == ItemKind.TIER:
            frozen.append(Frozen(kind, None, awards.tier_slug))
        elif kind == ItemKind.BADGE:
            if item.id is None or item.id not in badges:
                raise not_shareable()
            frozen.append(Frozen(kind, item.id, badges[item.id]))
        else:
            if item.id is None or item.id not in titles:
                raise not_shareable()
            frozen.append(Frozen(kind, item.id, titles[item.id][0]))
    if selection.show_avatar and (
        not config.allow_avatar or await live_avatar_ref(session, user_id) is None
    ):
        raise Conflict(
            "Your profile photo can't be shown on this card.", code="avatar_not_available"
        )
    flags = Flags(
        show_name=selection.show_name,
        show_avatar=selection.show_avatar,
        show_city=selection.show_city,
        show_area=selection.show_area,
        show_profile_link=selection.show_profile_link,
    )
    return frozen, flags


_KIND_ORDER = {
    ItemKind.TITLE.value: 0,
    ItemKind.DEED_COUNT.value: 1,
    ItemKind.TIER.value: 2,
    ItemKind.BADGE.value: 3,
}


def display_order(
    items: Sequence[Item],
    title_months: dict[uuid.UUID, int],
    thresholds: dict[uuid.UUID, int],
) -> list[Item]:
    """The most meaningful first (PO 2026-11-29): Kindness Hero titles (newest month first),
    the verified-deed count, the tier, then badges (higher milestones first). Ties keep the
    member's order, so the wide card never hides a title behind "and N more"."""

    def key(pair: tuple[int, Item]) -> tuple[int, int, int]:
        position, item = pair
        ref = uuid.UUID(item.ref) if item.ref else None
        if item.kind == ItemKind.TITLE.value and ref is not None:
            secondary = -title_months.get(ref, 0)
        elif item.kind == ItemKind.BADGE.value and ref is not None:
            secondary = -thresholds.get(ref, 0)
        else:
            secondary = 0
        return (_KIND_ORDER[item.kind], secondary, position)

    return [item for _, item in sorted(enumerate(items), key=key)]


async def live(
    session: AsyncSession,
    user_id: uuid.UUID,
    frozen: Sequence[Frozen],
    flags: Flags,
    config: ShowcaseConfig,
) -> Live:
    """The re-check (D127): what the share may show now, or why it must be switched off."""
    user = await identity.get_user(session, user_id)
    if user is None or not await identity.is_active(session, user_id):
        return Live(None, None, inactive=True)
    awards = await shareable_awards(session, user_id)
    badges = {b.id: b.label for b in awards.badges}
    all_titles = {t.id for t in awards.titles}
    titles = _shareable_titles(awards, config)
    order = [slug for slug, _ in awards.tiers]
    tier_labels = dict(awards.tiers)
    title_months = {t.id: t.period_month.toordinal() for t in awards.titles}
    thresholds = {b.id: b.threshold for b in awards.badges}
    count: int | None = None
    items: list[Item] = []
    changed = False
    for f in frozen:
        if f.kind == ItemKind.DEED_COUNT:
            if count is None:
                count = await deeds.verified_deed_count(session, user_id)
            value = min(int(f.value), count)
            changed |= value != int(f.value)
            if value > 0:
                items.append(Item(f.kind.value, None, str(value), deed_count_label(value)))
        elif f.kind == ItemKind.TIER:
            if f.value not in order or awards.tier_slug not in order:
                changed = True
                continue
            slug = order[min(order.index(f.value), order.index(awards.tier_slug))]
            changed |= slug != f.value
            items.append(Item(f.kind.value, None, slug, tier_label(tier_labels[slug])))
        elif f.kind == ItemKind.BADGE:
            if f.ref_id is None or f.ref_id not in badges:
                return Live(None, RevokeReason.AWARD_WITHDRAWN)
            items.append(Item(f.kind.value, str(f.ref_id), f.value, badge_label(badges[f.ref_id])))
        else:
            if f.ref_id is None or f.ref_id not in all_titles:
                return Live(None, RevokeReason.AWARD_WITHDRAWN)
            if f.ref_id not in titles:
                changed = True
                continue
            items.append(Item(f.kind.value, str(f.ref_id), f.value, titles[f.ref_id][1]))
    if not items:
        return Live(None, RevokeReason.NOTHING_VALID)
    items = display_order(items, title_months, thresholds)
    avatar = None
    if flags.show_avatar and config.allow_avatar:
        avatar = await live_avatar_ref(session, user_id)
    content = CardContent(
        name=user.display_name if flags.show_name else None,
        tone=tone_for(user.handle),
        avatar_ref=avatar,
        city=(user.city or None) if flags.show_city else None,
        area=(user.area or None) if flags.show_area else None,
        handle=user.handle if flags.show_profile_link else None,
        items=tuple(items),
    )
    return Live(content, None, changed)


# --------------------------------------------------- D136 explanations and wording


WHO_VERIFIES = (
    "Verification is done by other people in the community, not by Good Deeds staff, an "
    "employer or an official body. Good Deeds checks each confirmation's time and place, and "
    "reviews unusual activity. It does not check identity documents or backgrounds."
)
VERIFIED_DEEDS = (
    "Each one was confirmed in person by someone else, the person who was helped or a witness, "
    "who scanned this member's live Good Deeds QR code at the time and place. Members can't "
    "verify their own deeds."
)
TIER = (
    "An overall level that grows with verified good deeds over time. "
    "It's not a rating of the person."
)
BADGES = "Milestones for verified good deeds, such as the first one or the tenth."


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


_PLACE_WORDS = {"ward": "an area", "city": "a city", "state": "a state", "country": "the country"}


def _minimum_text(min_deeds: int, min_reporters: int) -> str | None:
    if min_deeds > 0 and min_reporters > 0:
        deeds_part = _plural(min_deeds, "deed", "deeds")
        people = _plural(min_reporters, "person", "different people")
        return f"at least {deeds_part} confirmed by at least {people}"
    if min_deeds > 0:
        return f"at least {_plural(min_deeds, 'deed', 'deeds')}"
    return None


def hero_text(
    min_deeds: int,
    min_reporters: int,
    *,
    levels: Sequence[str] = ("ward",),
    minimums: dict[str, tuple[int, int]] | None = None,
) -> str:
    """The Kindness Hero line for the levels of the titles on the card (SEC6C note a): "in an
    area", "in a city", or "in an area or city", with each level's configured minimums."""
    kinds = [k for k in ("ward", "city", "state", "country") if k in set(levels)] or ["ward"]
    where = " or ".join(_PLACE_WORDS[k] for k in kinds)
    where = where.replace(" or a ", " or ").replace(" or the ", " or ")
    text = f"Awarded to the top member for verified good deeds in {where} for a completed month"
    table = minimums or {"ward": (min_deeds, min_reporters)}
    parts = [
        (k, found) for k in kinds if (found := _minimum_text(*table.get(k, (0, 0)))) is not None
    ]
    if not parts:
        return f"{text}."
    if len(kinds) == 1:
        return f"{text} ({parts[0][1]})."
    names = {"ward": "Area", "city": "City", "state": "State", "country": "Country"}
    listed = "; ".join(f"{names[k]} titles need {found}" for k, found in parts)
    return f"{text} ({listed})."


def explanations(
    kinds: set[str], awards: ShareableAwards, title_levels: Sequence[str] = ()
) -> list[Explanation]:
    """D136: one line per term on the card, only for terms present; "Who verifies" always."""
    out: list[Explanation] = []
    if ItemKind.DEED_COUNT in kinds:
        out.append(Explanation(term="Verified good deeds", text=VERIFIED_DEEDS))
    if ItemKind.TIER in kinds:
        names = ", ".join(label for _, label in awards.tiers)
        out.append(Explanation(term=f"Tier ({names})", text=TIER))
    if ItemKind.TITLE in kinds:
        out.append(
            Explanation(
                term="Kindness Hero",
                text=hero_text(
                    awards.hero_min_deeds,
                    awards.hero_min_reporters,
                    levels=title_levels or ("ward",),
                    minimums=awards.hero_minimums,
                ),
            )
        )
    if ItemKind.BADGE in kinds:
        out.append(Explanation(term="Badges", text=BADGES))
    out.append(Explanation(term="Who verifies", text=WHO_VERIFIES))
    return out


async def explain(
    session: AsyncSession, user_id: uuid.UUID, content: CardContent
) -> list[Explanation]:
    awards = await shareable_awards(session, user_id)
    level_of = {str(t.id): t.level_kind for t in awards.titles}
    levels = [level_of[i.ref] for i in content.items if i.kind == "title" and i.ref in level_of]
    return explanations(content.kinds, awards, levels)


MAX_DESCRIPTION = 300


def og_title(content: CardContent) -> str:
    if content.name:
        return f"{content.name} is recognised for kindness on Good Deeds"
    return "Recognised for kindness on Good Deeds"


def og_description(content: CardContent) -> str:
    text = " · ".join(i.label for i in content.items)
    return text if len(text) <= MAX_DESCRIPTION else text[: MAX_DESCRIPTION - 1].rstrip() + "…"


LINK = "{link}"
SUGGESTED_TEXTS: dict[str, str] = {
    "humble": (
        "I'm grateful to have been recognised on Good Deeds, where every good deed is confirmed "
        "in person by someone who saw it. Small acts add up. {link}"
    ),
    "grateful": (
        "Thank you to everyone in my community who took the time to recognise these good deeds "
        "on Good Deeds. It means a lot. {link}"
    ),
    "inviting": (
        "Kindness is better together. If you see someone doing a good deed, recognise it on "
        "Good Deeds and help it count. {link}"
    ),
}


def suggested_texts(url: str | None) -> dict[str, str]:
    """Q105: three editable suggestions. ``{link}`` is left in until the share has a URL."""
    if url is None:
        return dict(SUGGESTED_TEXTS)
    return {tone: text.replace(LINK, url) for tone, text in SUGGESTED_TEXTS.items()}
