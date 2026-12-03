"""Deeds, QR scans, same-act groups, invites, the verification ledger and self-logs.

docs/M2-DESIGN.md §2.2 to §2.7. Invariants live in the database (check constraints, unique
constraints, partial unique indexes); services map ``IntegrityError`` to error codes by
constraint name, so names here are part of the contract.

``verification_events`` and ``deed_revisions`` are append-only: migration 0005 attaches the
``forbid_modification()`` trigger to both.

Precise locations are stored as ``geography(Point, 4326)`` and are never returned by the API in
M2. Each location column has an explicit GiST index (``spatial_index=False`` on the type, so the
index is a normal metadata ``Index`` that Alembic can compare).

M3 (docs/M3-DESIGN.md §2.1, migration 0013): ``areas`` is reference data (Bangalore ward
boundaries with a familiar display name), and ``deeds.area_id`` is resolved from the deed's own
point in this module, so no other module ever sees coordinates (D39).

M4 (docs/M4-DESIGN.md §2.2, D65, migration 0019): the location hierarchy ``regions`` (country,
state, city, ward) with its closure table ``region_closure``; each area is one ward region.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from geoalchemy2 import Geography, WKBElement
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


def _point() -> Geography:
    return Geography(geometry_type="POINT", srid=4326, spatial_index=False)


def _multipolygon() -> Geography:
    return Geography(geometry_type="MULTIPOLYGON", srid=4326, spatial_index=False)


def _enum(cls: type[StrEnum], name: str, length: int = 20) -> Enum:
    """A non-native enum stored as a string, with a CHECK constraint named ``ck_<table>_<name>``."""
    return Enum(
        cls,
        create_constraint=True,
        name=name,
        native_enum=False,
        length=length,
        values_callable=lambda e: [m.value for m in e],
    )


def _users_fk(ondelete: str = "RESTRICT") -> ForeignKey:
    return ForeignKey("users.id", ondelete=ondelete)


class ScanMethod(StrEnum):
    QR = "qr"
    MANUAL_CODE = "manual_code"


class DeedStatus(StrEnum):
    PENDING = "pending"
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    REJECTED = "rejected"
    REMOVED = "removed"
    WITHDRAWN = "withdrawn"


class VerificationMethod(StrEnum):
    QR_SCAN = "qr_scan"
    INVITE_ACCEPT = "invite_accept"
    # M7A: the inviter's referral credit deed (no scan, no location, system reporter).
    REFERRAL = "referral"


class ReferralStatus(StrEnum):
    """Confirmation lifecycle of one inviter→invitee referral (M7A link + M7B QR).

    A shareable-link referral (M7A) is created ``confirmed`` directly. An in-person QR referral
    (M7B) is created ``awaiting_confirmation`` and the inviter confirms or declines; it expires if
    neither happens within the window. Credit (the inviter's Verified Deed) is tracked separately by
    ``credit_deed_id`` and only awarded while ``confirmed`` — joining never grants points by itself.
    ``declined``/``expired`` are terminal.
    """

    AWAITING_CONFIRMATION = "awaiting_confirmation"
    CONFIRMED = "confirmed"
    DECLINED = "declined"
    EXPIRED = "expired"


class ReferralSource(StrEnum):
    """How the referral was captured: a shared link (M7A) or an in-person QR scan (M7B)."""

    LINK = "link"
    QR = "qr"


class InviteSentVia(StrEnum):
    WHATSAPP = "whatsapp"
    SHARE_SHEET = "share_sheet"
    COPY_LINK = "copy_link"
    OTHER = "other"


class InviteStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class VerificationEventKind(StrEnum):
    QR_VERIFIED = "qr_verified"
    INVITE_ACCEPTED = "invite_accepted"
    INVITE_EXPIRED = "invite_expired"
    WITHDRAWN = "withdrawn"
    REJECTED = "rejected"


class RegionKind(StrEnum):
    COUNTRY = "country"
    STATE = "state"
    CITY = "city"
    WARD = "ward"


class Region(Base):
    """One place in the location hierarchy ward → city → state → country (M4 D65, §2.2).

    Seeded by migration 0019 (India, Karnataka, Bangalore and one ward per ``areas`` row); more
    are added only through ``python -m app.modules.deeds.cli add-region`` (audited, no HTTP
    route). Database triggers (0019) enforce the parent kind (ward under a city, city under a
    state, state under a country), keep ``kind``, ``parent_id`` and ``code`` fixed once written,
    and fill ``region_closure``. ``code`` is stable (``IN``, ``IN-KA``, ``IN-KA-BLR``, a ward is
    the city code plus its ``areas.ward_code``, e.g. ``IN-KA-BLR-GBA-C040``); only ``name`` is
    ever shown.
    """

    __tablename__ = "regions"
    __table_args__ = (
        UniqueConstraint("code", name="uq_regions_code"),
        CheckConstraint("(kind = 'country') = (parent_id IS NULL)", name="parent_by_kind"),
        CheckConstraint("length(btrim(name)) BETWEEN 1 AND 80", name="name_length"),
        CheckConstraint("code ~ '^[A-Z0-9]+(-[A-Z0-9]+)*$'", name="code_format"),
        Index("ix_regions_parent_id", "parent_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[RegionKind] = mapped_column(_enum(RegionKind, "region_kind"))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("regions.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(80))
    code: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RegionClosure(Base):
    """Every (ancestor, descendant) pair of ``regions``, including each region with itself at
    depth 0 (§2.2). Written only by the ``regions_add_closure`` trigger when a region is
    inserted; rows are never updated (trigger) and go with their region."""

    __tablename__ = "region_closure"
    __table_args__ = (
        CheckConstraint("(depth = 0) = (ancestor_id = descendant_id)", name="depth_valid"),
        CheckConstraint("depth BETWEEN 0 AND 3", name="depth_range"),
        Index("ix_region_closure_descendant_id", "descendant_id"),
    )

    ancestor_id: Mapped[int] = mapped_column(
        ForeignKey("regions.id", ondelete="CASCADE"), primary_key=True
    )
    descendant_id: Mapped[int] = mapped_column(
        ForeignKey("regions.id", ondelete="CASCADE"), primary_key=True
    )
    depth: Mapped[int] = mapped_column(SmallInteger)


class Area(Base):
    """A Bangalore area (one ward of the official boundary dataset). M3-DESIGN §2.1, D39.

    Seeded by migration 0013 (re-seeded by 0017) from ``deeds/data/bangalore_areas.geojson``. Only
    ``name`` is ever shown; ``ward_code`` is kept for audit, re-imports and a later join to the
    official ward names, and is never returned by any API.
    On a shared border the lowest ``id`` wins, so ids are part of the seed.
    """

    __tablename__ = "areas"
    __table_args__ = (
        UniqueConstraint("ward_code", name="uq_areas_ward_code"),
        UniqueConstraint("region_id", name="uq_areas_region_id"),
        CheckConstraint("length(btrim(name)) BETWEEN 1 AND 40", name="name_length"),
        Index("ix_areas_boundary", "boundary", postgresql_using="gist"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(80))
    city: Mapped[str] = mapped_column(String(40))
    boundary: Mapped[WKBElement] = mapped_column(_multipolygon())
    # Dataset name, publisher, publication date and licence (attribution on /terms if needed).
    source: Mapped[str] = mapped_column(String(120))
    ward_code: Mapped[str] = mapped_column(String(20))
    # The ward region of this area (M4 D65; one each, backfilled by 0019). An insert without it
    # takes the ward region coded ``<city region code>-<ward_code>`` (trigger
    # ``areas_assign_region``), so a ward re-import keeps its regions; it must be a ward.
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="RESTRICT"))


class QrScan(Base):
    """One row per accepted scan (QR or ID + manual code). §2.2."""

    __tablename__ = "qr_scans"
    __table_args__ = (
        # ROADMAP single-use: one scan per (doer, token window, witness).
        UniqueConstraint(
            "doer_user_id",
            "token_window",
            "witness_user_id",
            name="uq_qr_scans_doer_window_witness",
        ),
        # ROADMAP (doer, witness, IST day). An abandoned scan also uses up the pair-day.
        UniqueConstraint(
            "doer_user_id", "witness_user_id", "scan_day", name="uq_qr_scans_doer_witness_day"
        ),
        CheckConstraint("doer_user_id <> witness_user_id", name="not_self"),
        CheckConstraint("accuracy_m > 0", name="accuracy_positive"),
        # The purge job looks for unconsumed scans past their expiry.
        Index(
            "ix_qr_scans_unconsumed_expires_at",
            "expires_at",
            postgresql_where=text("consumed_at IS NULL"),
        ),
        Index("ix_qr_scans_location", "location", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    witness_user_id: Mapped[uuid.UUID] = mapped_column(_users_fk())
    doer_user_id: Mapped[uuid.UUID] = mapped_column(_users_fk())
    scan_method: Mapped[ScanMethod] = mapped_column(_enum(ScanMethod, "scan_method"))
    token_window: Mapped[int] = mapped_column(BigInteger)
    scanned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # IST date of scanned_at, set by the app (the conversion is not immutable).
    scan_day: Mapped[date] = mapped_column(Date)
    location: Mapped[WKBElement] = mapped_column(_point())
    accuracy_m: Mapped[int] = mapped_column(Integer)
    device_hash: Mapped[str | None] = mapped_column(String(64))
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    limits_version: Mapped[int] = mapped_column(Integer)


# Travel-speed checks read the latest scans of a witness and of a doer.
Index("ix_qr_scans_witness_scanned_at", QrScan.witness_user_id, QrScan.scanned_at.desc())
Index("ix_qr_scans_doer_scanned_at", QrScan.doer_user_id, QrScan.scanned_at.desc())


class SameActGroup(Base):
    """Reports of one act: within ``radius_m`` and ``window_minutes`` of the anchor. §2.3.

    The parameters are copied from config at creation, so a later config change never reshuffles
    existing groups. ``centre`` is null for a group anchored by a deed with no location; such a
    group never matches anything.
    """

    __tablename__ = "same_act_groups"
    __table_args__ = (
        CheckConstraint(
            "counted_count <= cap AND counted_count <= verified_count", name="counted_within_cap"
        ),
        CheckConstraint(
            "verified_count >= 0 AND counted_count >= 0 AND distinct_reporters >= 0 "
            "AND distinct_reporters <= verified_count",
            name="counters_valid",
        ),
        CheckConstraint(
            "radius_m > 0 AND window_minutes > 0 AND cap > 0", name="parameters_positive"
        ),
        Index("ix_same_act_groups_centre", "centre", postgresql_using="gist"),
        Index("ix_same_act_groups_doer_anchor_at", "doer_user_id", "anchor_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    doer_user_id: Mapped[uuid.UUID] = mapped_column(_users_fk())
    centre: Mapped[WKBElement | None] = mapped_column(_point())
    # The anchor report's server grouping time (scan time / invite reported_at), never its
    # occurred_at (L7-A).
    anchor_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    radius_m: Mapped[int] = mapped_column(Integer)
    window_minutes: Mapped[int] = mapped_column(Integer)
    cap: Mapped[int] = mapped_column(Integer)
    # PRD `report_count`.
    verified_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    counted_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    distinct_reporters: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    limits_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Deed(Base):
    """A deed reported by a witness about a doer. §2.4.

    ``counts_for_points`` is mutable: it is set at grouping time and can flip false -> true when
    a counted report in the same group is withdrawn and this one is promoted (D13).
    """

    __tablename__ = "deeds"
    __table_args__ = (
        # PRD: never verify your own deed.
        CheckConstraint(
            "doer_user_id IS NULL OR doer_user_id <> reporter_user_id", name="not_self"
        ),
        CheckConstraint(
            "status <> 'verified' OR (doer_user_id IS NOT NULL AND verified_at IS NOT NULL "
            "AND same_act_group_id IS NOT NULL)",
            name="verified_has_doer",
        ),
        CheckConstraint(
            "status <> 'pending' OR (verification_method = 'invite_accept' "
            "AND doer_user_id IS NULL)",
            name="pending_is_invite",
        ),
        CheckConstraint(
            "verification_method <> 'qr_scan' OR scan_id IS NOT NULL", name="qr_has_scan"
        ),
        CheckConstraint(
            "NOT counts_for_points OR same_act_group_id IS NOT NULL", name="counts_needs_group"
        ),
        CheckConstraint(
            "verification_method <> 'qr_scan' OR location IS NOT NULL", name="qr_has_location"
        ),
        CheckConstraint("(status = 'withdrawn') = (withdrawn_at IS NOT NULL)", name="withdrawn_at"),
        CheckConstraint(
            "beneficiaries_count IS NULL OR beneficiaries_count BETWEEN 1 AND 10000",
            name="beneficiaries_range",
        ),
        CheckConstraint(
            "location_accuracy_m IS NULL OR location_accuracy_m > 0",
            name="location_accuracy_positive",
        ),
        # (doer, reporter, IST day) for both paths; the QR path is also covered on qr_scans. M7A:
        # referral credit deeds are excluded — one inviter can earn several in a day (all with the
        # system reporter), and duplicate credit is prevented at the ``referrals`` level instead.
        Index(
            "uq_deeds_pair_day",
            "doer_user_id",
            "reporter_user_id",
            "report_day",
            unique=True,
            postgresql_where=text("doer_user_id IS NOT NULL AND verification_method <> 'referral'"),
        ),
        Index("ix_deeds_location", "location", postgresql_using="gist"),
        Index("ix_deeds_doer_occurred_at", "doer_user_id", "occurred_at"),
        Index("ix_deeds_same_act_group_id", "same_act_group_id"),
        # Profile "Verified Deeds" count (D4, D15: counted reports only).
        Index(
            "ix_deeds_doer_counted",
            "doer_user_id",
            postgresql_where=text("status = 'verified' AND counts_for_points"),
        ),
        # Fraud detector window reads (verified_edges, M5 §3.1; migration 0027).
        Index(
            "ix_deeds_verified_at",
            "verified_at",
            postgresql_where=text("status = 'verified'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    reporter_user_id: Mapped[uuid.UUID] = mapped_column(_users_fk())
    # Null while an invite is pending.
    doer_user_id: Mapped[uuid.UUID | None] = mapped_column(_users_fk())
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(1000))
    beneficiaries_count: Mapped[int | None] = mapped_column(Integer)
    # Precise; never returned by the API in M2. Always set for QR deeds.
    location: Mapped[WKBElement | None] = mapped_column(_point())
    location_accuracy_m: Mapped[int | None] = mapped_column(Integer)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # IST date of reported_at, set by the app.
    report_day: Mapped[date] = mapped_column(Date)
    status: Mapped[DeedStatus] = mapped_column(_enum(DeedStatus, "deed_status"))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verification_method: Mapped[VerificationMethod] = mapped_column(
        _enum(VerificationMethod, "verification_method")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("qr_scans.id", ondelete="RESTRICT"), unique=True
    )
    same_act_group_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("same_act_groups.id", ondelete="RESTRICT")
    )
    counts_for_points: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    prize_rank_eligible: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    limits_version: Mapped[int] = mapped_column(Integer)
    # Coarse public area (M3 D39), resolved from ``location`` when the deed is created or
    # accepted; null shows as "Bangalore". No index: lookups go from the deed's point to areas.
    area_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("areas.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


# A reporter's own deeds, newest first; also the monthly reporting limit's count (D16).
Index("ix_deeds_reporter_reported_at", Deed.reporter_user_id, Deed.reported_at.desc())


class Invite(Base):
    """A single-use invite link for a pending deed. §2.5. Only the token's hash is stored."""

    __tablename__ = "invites"
    __table_args__ = (
        CheckConstraint(
            "(status = 'accepted') = (accepted_by IS NOT NULL AND accepted_at IS NOT NULL)",
            name="accepted_together",
        ),
        CheckConstraint("accepted_by IS NULL OR accepted_by <> reporter_user_id", name="not_self"),
        # Daily invite count per reporter (IST day).
        Index("ix_invites_reporter_created_day", "reporter_user_id", "created_day"),
        # The expiry job.
        Index(
            "ix_invites_pending_expires_at",
            "expires_at",
            postgresql_where=text("status = 'pending'"),
        ),
        # Shared-device accepts per reporter-doer pair per month (D6).
        Index(
            "ix_invites_shared_device_pair",
            "reporter_user_id",
            "accepted_by",
            "accepted_at",
            postgresql_where=text("shared_device"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    deed_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deeds.id", ondelete="RESTRICT"), unique=True
    )
    reporter_user_id: Mapped[uuid.UUID] = mapped_column(_users_fk())
    # sha256 hex of the raw token; the raw token is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    sent_via: Mapped[InviteSentVia] = mapped_column(_enum(InviteSentVia, "invite_sent_via"))
    status: Mapped[InviteStatus] = mapped_column(_enum(InviteStatus, "invite_status"))
    shared_device: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # IST day, used for the daily count.
    created_day: Mapped[date] = mapped_column(Date)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reissued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(_users_fk())
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # PRD `accepted_phone`, as a keyed hash (DPDP).
    accepted_phone_hash: Mapped[str | None] = mapped_column(String(64))


class Referral(Base):
    """One member's referral of another (M7A link, M7B in-person QR; docs/M7A-DESIGN.md,
    docs/M7B-DESIGN.md).

    A link referral is created ``confirmed``; a QR referral is created ``awaiting_confirmation`` and
    the inviter confirms (optionally leaving a recognition note), declines, or lets it expire. The
    inviter earns one Verified Deed when the invitee completes their first independently-verified
    deed — but only while ``confirmed`` — at most once per invitee (tracked by ``credit_deed_id``,
    independent of the confirmation ``status``, D-M7B-5). Only one *active*
    (awaiting/confirmed) referral may exist per invitee; a declined/expired one can be replaced if
    the person is invited again.
    """

    __tablename__ = "referrals"
    __table_args__ = (
        CheckConstraint("inviter_user_id <> invitee_user_id", name="not_self"),
        # Credit is tracked by the deed id + its time together, independent of confirmation status.
        CheckConstraint(
            "(credit_deed_id IS NULL) = (credited_at IS NULL)", name="credit_consistent"
        ),
        # One active referral per invitee; declined/expired free the invitee for a re-invite (O3).
        Index(
            "uq_referrals_active_invitee",
            "invitee_user_id",
            unique=True,
            postgresql_where=text("status IN ('awaiting_confirmation', 'confirmed')"),
        ),
        Index("ix_referrals_inviter_user_id", "inviter_user_id"),
        Index("ix_referrals_qualifying_deed_id", "qualifying_deed_id"),
        # The expiry sweep over awaiting referrals.
        Index(
            "ix_referrals_awaiting_expires_at",
            "expires_at",
            postgresql_where=text("status = 'awaiting_confirmation'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    inviter_user_id: Mapped[uuid.UUID] = mapped_column(_users_fk())
    invitee_user_id: Mapped[uuid.UUID] = mapped_column(_users_fk())
    source: Mapped[ReferralSource] = mapped_column(
        _enum(ReferralSource, "referral_source"), default=ReferralSource.LINK
    )
    status: Mapped[ReferralStatus] = mapped_column(
        _enum(ReferralStatus, "referral_status", length=30), default=ReferralStatus.CONFIRMED
    )
    # M7B: when an awaiting QR referral expires if the inviter never confirms (null for link).
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    declined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # M7B recognition note (optional): a generic dropdown value and/or free text. Never a deed.
    recognition_kind: Mapped[str | None] = mapped_column(String(40))
    recognition_note: Mapped[str | None] = mapped_column(String(500))
    # The invitee's first independently-verified deed that earned the credit (null until credited).
    qualifying_deed_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("deeds.id", ondelete="RESTRICT")
    )
    # The inviter's referral Verified Deed (null until credited).
    credit_deed_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("deeds.id", ondelete="RESTRICT")
    )
    credited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class VerificationEvent(Base):
    """Append-only ledger of deed status transitions (PRD ``VerificationEvent``). §2.6."""

    __tablename__ = "verification_events"
    __table_args__ = (Index("ix_verification_events_deed_id", "deed_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    deed_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("deeds.id", ondelete="RESTRICT"))
    kind: Mapped[VerificationEventKind] = mapped_column(
        _enum(VerificationEventKind, "verification_event_kind", length=30)
    )
    # Witness, accepting doer, or null for the system. No FK, like audit_log.actor_id.
    actor_user_id: Mapped[uuid.UUID | None]
    scan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("qr_scans.id", ondelete="RESTRICT")
    )
    # Plausibility figures only; never raw coordinates.
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DeedRevision(Base):
    """Append-only history of reporter edits (D7). §2.6b."""

    __tablename__ = "deed_revisions"
    __table_args__ = (Index("ix_deed_revisions_deed_id_created_at", "deed_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    deed_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("deeds.id", ondelete="RESTRICT"))
    editor_user_id: Mapped[uuid.UUID] = mapped_column(_users_fk())
    # Only the changed fields: category, description, beneficiaries_count.
    old_values: Mapped[dict[str, Any]] = mapped_column(JSONB)
    new_values: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SelfLog(Base):
    """A private self-logged deed (D3). No link to deeds, scans or groups. §2.7."""

    __tablename__ = "self_logs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # CASCADE: self-logs are private and are deleted with the account (D8).
    user_id: Mapped[uuid.UUID] = mapped_column(_users_fk("CASCADE"))
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(1000))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    location: Mapped[WKBElement | None] = mapped_column(_point())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


Index("ix_self_logs_user_created_at", SelfLog.user_id, SelfLog.created_at.desc())
