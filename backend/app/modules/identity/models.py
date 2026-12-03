import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Role(StrEnum):
    MEMBER = "member"
    MODERATOR = "moderator"
    ADMIN = "admin"


class UserStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    BLOCKED = "blocked"


def _enum(cls: type[StrEnum], name: str) -> Enum:
    return Enum(
        cls,
        create_constraint=True,
        name=name,
        native_enum=False,
        length=20,
        values_callable=lambda e: [m.value for m in e],
    )


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("handle = lower(handle)", name="handle_lowercase"),
        CheckConstraint(
            "(phone_e164 IS NULL) = (phone_verified_at IS NULL)", name="phone_verified_together"
        ),
        # A picture pointer is only ever written by the AvatarChanged handler, with its time.
        CheckConstraint(
            "avatar_ref IS NULL OR avatar_changed_at IS NOT NULL", name="avatar_ref_has_time"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str | None] = mapped_column(String(320), unique=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_hash: Mapped[str | None] = mapped_column(String(200))

    display_name: Mapped[str] = mapped_column(String(60))
    handle: Mapped[str] = mapped_column(String(30), unique=True)
    city: Mapped[str] = mapped_column(String(60), default="Bangalore")
    area: Mapped[str | None] = mapped_column(String(80))
    bio: Mapped[str | None] = mapped_column(String(280))

    # Only verified numbers are stored, so the unique constraint means one phone per account.
    phone_e164: Mapped[str | None] = mapped_column(String(20), unique=True)
    phone_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # User declared they are 18+. Date of birth is not stored (DPDP data minimisation).
    adult_declared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # M6A (D117, migration 0032): the live profile picture, as an opaque media reference
    # (``{photo_id}-{key_version}``, never a URL), and the ``changed_at`` of the AvatarChanged
    # event that set it, so an older event never overwrites a newer one.
    avatar_ref: Mapped[str | None] = mapped_column(String(80))
    avatar_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # M7A: a non-loginable system account (the "Good Deeds" referral reporter). Never shown in
    # search, leaderboards or the feed; only ever the reporter on referral credit deeds.
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    role: Mapped[Role] = mapped_column(_enum(Role, "role"), default=Role.MEMBER)
    # Included in access tokens; bumping it invalidates every access token already issued.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[UserStatus] = mapped_column(
        _enum(UserStatus, "user_status"), default=UserStatus.ACTIVE
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class OAuthAccount(Base):
    __tablename__ = "oauth_accounts"
    __table_args__ = (UniqueConstraint("provider", "subject"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(20))
    subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    device_hash: Mapped[str | None] = mapped_column(String(64))
    # When the login that started this chain of rotations happened (absolute lifetime cap).
    session_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # "rotated" | "logout" | "revoked_all". Only "rotated" tokens qualify for the reuse grace.
    revoked_reason: Mapped[str | None] = mapped_column(String(20))
    # users.token_version when issued; "revoke all" bumps it, so older tokens never revive.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OtpPurpose(StrEnum):
    """What a code may be used for. A code only ever works for its own purpose."""

    PHONE_VERIFY = "phone_verify"
    PASSWORD_RESET = "password_reset"


class PhoneOtp(Base):
    __tablename__ = "phone_otps"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[OtpPurpose] = mapped_column(
        _enum(OtpPurpose, "otp_purpose"),
        default=OtpPurpose.PHONE_VERIFY,
        server_default=OtpPurpose.PHONE_VERIFY.value,
    )
    phone_e164: Mapped[str] = mapped_column(String(20), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserDevice(Base):
    """Devices seen per user (keyed hash of the browser's device ID), for fraud checks."""

    __tablename__ = "user_devices"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    device_hash: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Consent(Base):
    """A consent the user granted (terms, privacy notice) at a specific document version."""

    __tablename__ = "consents"
    __table_args__ = (UniqueConstraint("user_id", "consent_type", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    consent_type: Mapped[str] = mapped_column(String(40))
    version: Mapped[str] = mapped_column(String(20))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DoerCode(Base):
    """A user's permanent short ID plus the key version used to sign rotating QR tokens.

    Bumping `key_version` invalidates every QR token issued before.
    """

    __tablename__ = "doer_codes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    short_id: Mapped[str] = mapped_column(String(12), unique=True)
    key_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PhoneHistory(Base):
    """Every phone number ever verified, by keyed hash. Append-only.

    One number can only ever belong to one account, even after it is released or the
    account is deleted, so a SIM can't be reused to farm accounts. No FK on purpose:
    the row outlives the account, and only the hash is kept (DPDP minimisation).
    """

    __tablename__ = "phone_history"

    phone_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(index=True)
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class InviteConsumption(Base):
    """M7B: one in-person invite-QR token-window is consumed by exactly one registration, so a
    replayed or screenshotted token can't register again (D-M7B-1). ``window`` is the token's 30s
    time-bucket; the pair (inviter, window) is unique, which also resolves concurrent scans to one.
    """

    __tablename__ = "invite_consumptions"
    __table_args__ = (
        UniqueConstraint("inviter_user_id", "window", name="uq_invite_consumptions_inviter_window"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    inviter_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    window: Mapped[int] = mapped_column(Integer)
    invitee_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    consumed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class EmailVerification(Base):
    """A single-use, hashed email-verification token (M6B D140). TTL from the ``identity`` config
    (24 h); set-once ``consumed_at``. The newest unused token supersedes older ones (service)."""

    __tablename__ = "email_verifications"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
