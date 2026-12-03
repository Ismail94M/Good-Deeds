"""Identity public interface. Other modules may import only this file from identity.

Exposes: current_user / require_onboarded dependencies, user lookups and summaries,
fraud signals (phone and device hashes), and resolving a scanned QR token or a typed short ID
plus 6-digit code to a doer (used by deeds in M2). Everything else here backs the identity
router.
"""

import secrets
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

import jwt
import phonenumbers
from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from phonenumbers import PhoneNumberType
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.config import get_settings
from app.core.db import get_session
from app.core.errors import AppError, Conflict, Forbidden, NotFound, TooManyRequests, Unauthorized
from app.core.events import emit
from app.core.runtime_config import load
from app.core.security import (
    constant_time_equal,
    create_access_token,
    decode_access_token,
    hash_password,
    keyed_hash,
    new_opaque_token,
    sha256_hex,
    verify_password,
)
from app.core.sms import SmsProvider
from app.modules.identity import _qr
from app.modules.identity._limits import load_limits
from app.modules.identity._oauth import OAuthIdentity
from app.modules.identity.events import (
    EmailVerificationRequested,
    MemberReferred,
    PasswordChanged,
    PhoneVerified,
    SignupAttemptedForExistingEmail,
    UserAnonymised,
    UserRegistered,
)
from app.modules.identity.models import (
    Consent,
    DoerCode,
    EmailVerification,
    InviteConsumption,
    OAuthAccount,
    OtpPurpose,
    PhoneHistory,
    PhoneOtp,
    RefreshToken,
    Role,
    User,
    UserDevice,
    UserStatus,
)
from app.modules.identity.schemas import (
    AgeAndConsent,
    InviteQrResponse,
    Me,
    OnboardingStatus,
    PhoneStartResponse,
    ProfileUpdate,
    PublicProfile,
    QrCodeResponse,
    ReferralLink,
    ReferralPreview,
    SignupRequest,
    UserSummary,
)

__all__ = [
    # Email delivery (M6B): recipient lookup for the send job.
    "EmailRecipient",
    # Re-exported for subscribers (M6A §3.1 + M6B email): events other modules handle.
    "EmailVerificationRequested",
    "MemberReferred",
    "PasswordChanged",
    "SignupAttemptedForExistingEmail",
    "UserAnonymised",
    # Names, handles and picture references (``public_summaries``).
    "UserSummary",
    "invite_preview",
    # M7B in-person invite QR.
    "invite_qr",
    # M7A referral capture.
    "referral_link",
    "referral_preview",
    "resolve_invite_token",
    "system_user_id",
]

MIN_AGE_YEARS = 18
LAUNCH_TZ = ZoneInfo("Asia/Kolkata")
# Bump a version when the document changes; users are asked to accept again.
CURRENT_CONSENTS: dict[str, str] = {"terms": "2026-11", "privacy": "2026-11"}
_MOBILE_TYPES = {PhoneNumberType.MOBILE, PhoneNumberType.FIXED_LINE_OR_MOBILE}


def _now() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------- lookups


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await session.get(User, user_id)


_system_user_id: uuid.UUID | None = None


async def system_user_id(session: AsyncSession) -> uuid.UUID:
    """The "Good Deeds" system account id — the reporter on M7A referral credit deeds. Seeded by
    migration 0040; cached after the first lookup (the id is stable)."""
    global _system_user_id
    if _system_user_id is None:
        _system_user_id = await session.scalar(
            select(User.id).where(User.is_system.is_(True)).order_by(User.created_at).limit(1)
        )
        assert _system_user_id is not None, "system account missing (migration 0040)"
    return _system_user_id


async def is_active(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Whether the account exists and is active (not suspended or blocked)."""
    status = await session.scalar(select(User.status).where(User.id == user_id))
    return status == UserStatus.ACTIVE


async def active_user_ids(session: AsyncSession, user_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The ids among ``user_ids`` whose accounts exist and are active, in one query."""
    ids = set(user_ids)
    if not ids:
        return set()
    rows = await session.scalars(
        select(User.id).where(User.id.in_(ids), User.status == UserStatus.ACTIVE)
    )
    return set(rows)


async def active_user_ids_in_city(
    session: AsyncSession, user_ids: Iterable[uuid.UUID], city_names: Iterable[str]
) -> set[uuid.UUID]:
    """The active accounts among ``user_ids`` whose registered city is one of ``city_names``
    (trimmed, case-insensitive), in one query."""
    ids = set(user_ids)
    names = {name.strip().lower() for name in city_names}
    if not ids or not names:
        return set()
    rows = await session.scalars(
        select(User.id).where(
            User.id.in_(ids),
            User.status == UserStatus.ACTIVE,
            func.lower(func.trim(User.city)).in_(names),
        )
    )
    return set(rows)


async def active_admin_ids(session: AsyncSession) -> set[uuid.UUID]:
    """Every active admin account (M5: whether an appeal has an admin who may decide it)."""
    rows = await session.scalars(
        select(User.id).where(User.role == Role.ADMIN, User.status == UserStatus.ACTIVE)
    )
    return set(rows)


async def get_user_by_handle(session: AsyncSession, handle: str) -> User | None:
    # PT-002: a NUL byte or lone surrogate (e.g. in a path param) is no valid handle and would
    # otherwise raise deep in the driver (a 500); treat it as "no such user".
    if "\x00" in handle:
        return None
    try:
        handle.encode("utf-8")
    except UnicodeEncodeError:
        return None
    # M7A: the "Good Deeds" system account is never a lookupable profile.
    return await session.scalar(
        select(User).where(User.handle == handle.lower(), User.is_system.is_(False))
    )


async def device_hashes(session: AsyncSession, user_id: uuid.UUID) -> set[str]:
    """Device fingerprints seen for a user. A weak fraud signal: clients choose the ID."""
    rows = await session.scalars(
        select(UserDevice.device_hash).where(UserDevice.user_id == user_id)
    )
    return set(rows)


def device_hash(device_id: str) -> str:
    """Keyed hash of a client device ID. The only place that defines this convention."""
    return keyed_hash("device", device_id)


def phone_hash(phone_e164: str) -> str:
    return keyed_hash("phone", phone_e164)


async def phone_hashes(session: AsyncSession, user_id: uuid.UUID) -> set[str]:
    """Hashes of every number this user has ever verified (from phone_history)."""
    rows = await session.scalars(
        select(PhoneHistory.phone_hash).where(PhoneHistory.user_id == user_id)
    )
    return set(rows)


async def public_summaries(
    session: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, UserSummary]:
    """Handle, display name and profile-picture reference for each user found, in one query.
    Unknown IDs are left out. ``avatar_ref`` is None unless the account is active (D122)."""
    ids = set(user_ids)
    if not ids:
        return {}
    result = await session.execute(
        select(User.id, User.handle, User.display_name, User.avatar_ref, User.status).where(
            User.id.in_(ids)
        )
    )
    return {
        row.id: UserSummary(
            handle=row.handle,
            display_name=row.display_name,
            avatar_ref=row.avatar_ref if row.status == UserStatus.ACTIVE else None,
        )
        for row in result
    }


def public_profile(user: User, *, signed_in: bool = False) -> PublicProfile:
    """The profile header. The picture reference only for signed-in viewers (D119)."""
    return PublicProfile(
        handle=user.handle,
        display_name=user.display_name,
        city=user.city,
        area=user.area,
        bio=user.bio,
        joined_at=user.created_at,
        avatar=user.avatar_ref if signed_in and user.status == UserStatus.ACTIVE else None,
    )


# --------------------------------------------------- age, consent, onboarding


def is_adult(date_of_birth: date, today: date | None = None) -> bool:
    """18+ on today's date in Bangalore (not UTC, which lags IST until 05:30)."""
    today = today or datetime.now(LAUNCH_TZ).date()
    years = (
        today.year
        - date_of_birth.year
        - ((today.month, today.day) < (date_of_birth.month, date_of_birth.day))
    )
    return years >= MIN_AGE_YEARS


async def _record_age_and_consent(session: AsyncSession, user: User, data: AgeAndConsent) -> None:
    if not is_adult(data.date_of_birth):
        raise AppError("You must be 18 or older to use Good Deeds.", code="underage")
    user.adult_declared_at = user.adult_declared_at or _now()
    for consent_type, version in CURRENT_CONSENTS.items():
        await session.execute(
            insert(Consent)
            .values(id=uuid.uuid4(), user_id=user.id, consent_type=consent_type, version=version)
            .on_conflict_do_nothing(index_elements=["user_id", "consent_type", "version"])
        )


async def _has_current_consents(session: AsyncSession, user_id: uuid.UUID) -> bool:
    result = await session.execute(
        select(Consent.consent_type, Consent.version).where(
            Consent.user_id == user_id, Consent.withdrawn_at.is_(None)
        )
    )
    granted = {(row[0], row[1]) for row in result}
    return all((t, v) in granted for t, v in CURRENT_CONSENTS.items())


async def onboarding_status(session: AsyncSession, user: User) -> OnboardingStatus:
    consents = await _has_current_consents(session, user.id)
    adult = user.adult_declared_at is not None
    phone = user.phone_verified_at is not None
    return OnboardingStatus(
        adult=adult, consents=consents, phone=phone, complete=adult and consents and phone
    )


async def complete_age_and_consent(
    session: AsyncSession, user: User, data: AgeAndConsent, device_id: str | None
) -> None:
    await _record_age_and_consent(session, user, data)
    await session.flush()
    # The device is only recorded once the privacy notice (which covers it) is accepted.
    await record_device(session, user.id, device_id)


async def me(session: AsyncSession, user: User) -> Me:
    status = await onboarding_status(session, user)
    code = await _ensure_doer_code(session, user)
    return Me(
        id=user.id,
        email=user.email,
        email_verified=user.email_verified_at is not None,
        display_name=user.display_name,
        handle=user.handle,
        city=user.city,
        area=user.area,
        bio=user.bio,
        phone_e164=user.phone_e164,
        role=user.role,
        # The ID identifies a doer, so it is only shown once the account is fully set up.
        short_id=_qr.SHORT_ID_PREFIX + code.short_id if status.complete else None,
        created_at=user.created_at,
        onboarding=status,
        avatar=user.avatar_ref,
    )


# --------------------------------------------------- registration


async def _handle_taken(
    session: AsyncSession, handle: str, exclude: uuid.UUID | None = None
) -> bool:
    query = select(User.id).where(User.handle == handle)
    if exclude is not None:
        query = query.where(User.id != exclude)
    return await session.scalar(query) is not None


async def _generate_handle(session: AsyncSession, name: str | None) -> str:
    base = "".join(c for c in (name or "").lower() if c.isascii() and c.isalnum())[:20]
    base = base or "member"
    if len(base) < 3:
        base = f"{base}member"
    for _ in range(20):
        candidate = f"{base}{secrets.randbelow(10_000):04d}"
        if not await _handle_taken(session, candidate):
            return candidate
    return f"member{uuid.uuid4().hex[:12]}"


async def _ensure_doer_code(session: AsyncSession, user: User) -> DoerCode:
    code = await session.get(DoerCode, user.id)
    if code is not None:
        return code
    for _ in range(10):
        short_id = _qr.new_short_id()
        if await session.scalar(select(DoerCode.user_id).where(DoerCode.short_id == short_id)):
            continue
        code = DoerCode(user_id=user.id, short_id=short_id, key_version=1)
        session.add(code)
        await session.flush()
        return code
    raise RuntimeError("Could not allocate a unique short ID")


def _is_email_conflict(exc: IntegrityError) -> bool:
    """A concurrent sign-up won the email (PT-003: stay neutral for the email case)."""
    return "uq_users_email" in str(exc.orig)


def _unique_violation(exc: IntegrityError) -> Conflict:
    text = str(exc.orig)
    if "uq_users_handle" in text:
        return Conflict("That handle is taken. Please choose another.", code="handle_taken")
    if "uq_users_email" in text:
        return Conflict(
            "An account with this email already exists. Try logging in.", code="email_taken"
        )
    return Conflict("That conflicts with an existing account.", code="conflict")


async def register_with_password(session: AsyncSession, data: SignupRequest) -> User | None:
    """Register a password account, or, when the email already exists, do nothing visible and
    tell the existing owner by email (PT-003: the HTTP response must not reveal whether an email
    is registered). Returns the new ``User``, or ``None`` when the email was already taken. The
    caller never starts a session from this (sign-up is verify-first), so new and existing emails
    produce the same neutral response."""
    email = data.email.lower()
    existing_id = await session.scalar(select(User.id).where(User.email == email))
    if existing_id is not None:
        # Spend the same work as a real sign-up so timing doesn't reveal the account, then tell
        # the real owner out-of-band. No row is created and nothing is returned to the caller.
        await hash_password(data.password)
        emit(session, SignupAttemptedForExistingEmail(user_id=existing_id))
        await session.flush()
        return None
    if await _handle_taken(session, data.handle):
        raise Conflict("That handle is taken. Please choose another.", code="handle_taken")
    if not is_adult(data.date_of_birth):
        raise AppError("You must be 18 or older to use Good Deeds.", code="underage")

    user = User(
        email=email,
        password_hash=await hash_password(data.password),
        display_name=data.display_name,
        handle=data.handle,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:  # a concurrent sign-up took the email or handle
        # A concurrent email winner is treated like the duplicate case above: stay neutral.
        if _is_email_conflict(exc):
            return None
        raise _unique_violation(exc) from exc
    await _record_age_and_consent(session, user, data)
    await _ensure_doer_code(session, user)
    emit(session, UserRegistered(user_id=user.id, method="password"))
    # M6B: password sign-ups start unverified; send a verification email (OAuth is verified).
    emit(session, EmailVerificationRequested(user_id=user.id))
    # M7B in-person QR invite takes precedence over an M7A shared-link ref.
    if not await _capture_invite(session, user.id, data.invite_token):
        await _capture_referral(session, user.id, data.ref)
    await session.flush()
    return user


async def authenticate_password(session: AsyncSession, email: str, password: str) -> User:
    user = await session.scalar(select(User).where(User.email == email.lower()))
    # Always run argon2, even for unknown emails, so timing doesn't reveal accounts.
    ok = await verify_password(user.password_hash if user else None, password)
    if user is None or not ok:
        raise Unauthorized("Incorrect email or password.", code="bad_credentials")
    _ensure_active(user)
    return user


async def login_with_oauth(
    session: AsyncSession,
    identity: OAuthIdentity,
    ref: str | None = None,
    invite_token: str | None = None,
) -> User:
    account = await session.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == identity.provider, OAuthAccount.subject == identity.subject
        )
    )
    if account is not None:
        user = await session.get(User, account.user_id)
        assert user is not None
        _ensure_active(user)
        return user

    email = identity.email.lower() if identity.email and identity.email_verified else None
    if email and await session.scalar(select(User.id).where(User.email == email)):
        # Never link accounts automatically by email: a provider that mis-reports email
        # ownership would otherwise hand over someone else's account. Linking from inside
        # a logged-in session can be added later.
        raise Conflict(
            "An account with this email already exists. Log in the way you did before.",
            code="email_exists",
        )

    name = (identity.name or "").strip()[:60] or "Good Deeds member"
    user = User(
        email=email,
        email_verified_at=_now() if email else None,
        display_name=name,
        handle=await _generate_handle(session, identity.name),
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise _unique_violation(exc) from exc
    session.add(
        OAuthAccount(
            user_id=user.id, provider=identity.provider, subject=identity.subject, email=email
        )
    )
    await _ensure_doer_code(session, user)
    emit(session, UserRegistered(user_id=user.id, method=identity.provider))
    if not await _capture_invite(session, user.id, invite_token):
        await _capture_referral(session, user.id, ref)
    await session.flush()
    return user


async def _resolve_referrer(session: AsyncSession, ref: str | None) -> uuid.UUID | None:
    """The active, non-system account whose handle is ``ref`` (M7A), or None. Unknown/blank/system
    handles return None so a bad ref is simply ignored. Routed through ``get_user_by_handle`` so a
    NUL byte or lone surrogate in ``ref`` is a clean miss, not a 500 (PT-002 class; the public
    ``/referrals/preview`` passes ``ref`` straight through)."""
    if not ref or not ref.strip():
        return None
    user = await get_user_by_handle(session, ref.strip())
    if user is None or user.status != UserStatus.ACTIVE:
        return None
    return user.id


async def _capture_referral(session: AsyncSession, invitee_id: uuid.UUID, ref: str | None) -> None:
    """Record that ``invitee`` joined via ``ref`` (M7A): emit ``MemberReferred`` so deeds stores the
    link. Self-referral (ref resolves to the invitee) and unknown refs are ignored."""
    inviter_id = await _resolve_referrer(session, ref)
    if inviter_id is None or inviter_id == invitee_id:
        return
    emit(session, MemberReferred(inviter_user_id=inviter_id, invitee_user_id=invitee_id))


def referral_link(user: User) -> ReferralLink:
    """My shareable invite (M7A): code is my handle, URL opens sign-up pre-filled with it."""
    base = get_settings().web_base_url.rstrip("/")
    return ReferralLink(code=user.handle, url=f"{base}/join?ref={user.handle}")


async def referral_preview(session: AsyncSession, ref: str | None) -> ReferralPreview | None:
    """Who invited you (M7A): the inviter's public name for the join screen, or None if the ref is
    unknown/invalid."""
    inviter_id = await _resolve_referrer(session, ref)
    if inviter_id is None:
        return None
    user = await session.get(User, inviter_id)
    assert user is not None
    return ReferralPreview(handle=user.handle, display_name=user.display_name)


def _ensure_active(user: User) -> None:
    if user.status != UserStatus.ACTIVE:
        raise Forbidden("This account is not active. Contact support.", code="account_inactive")


# --------------------------------------------------- sessions


async def record_device(
    session: AsyncSession, user_id: uuid.UUID, device_id: str | None
) -> str | None:
    """Record the device (keyed hash only), but only after the privacy notice is accepted."""
    if not device_id or not await _has_current_consents(session, user_id):
        return None
    hashed = device_hash(device_id)
    await session.execute(
        insert(UserDevice)
        .values(user_id=user_id, device_hash=hashed)
        .on_conflict_do_update(
            index_elements=["user_id", "device_hash"], set_={"last_seen_at": func.now()}
        )
    )
    return hashed


async def issue_session(
    session: AsyncSession,
    user: User,
    device_id: str | None,
    session_started_at: datetime | None = None,
) -> tuple[str, datetime, str]:
    """Return (access_token, access_expires_at, raw_refresh_token)."""
    hashed_device = await record_device(session, user.id, device_id)
    now = _now()
    raw = new_opaque_token()
    session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=sha256_hex(raw),
            device_hash=hashed_device,
            session_started_at=session_started_at or now,
            token_version=user.token_version,
            expires_at=now + timedelta(days=get_settings().refresh_token_days),
        )
    )
    access, expires = create_access_token(user.id, user.role.value, user.token_version)
    await session.flush()
    return access, expires, raw


_SESSION_ENDED = "Your session has ended. Please log in again."


async def rotate_refresh_token(
    session: AsyncSession, raw: str, device_id: str | None
) -> tuple[User, str, datetime, str]:
    settings = get_settings()
    now = _now()
    token = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw)).with_for_update()
    )
    if token is None:
        raise Unauthorized(_SESSION_ENDED, code="session_expired")
    user = await session.get(User, token.user_id)
    assert user is not None

    if token.revoked_at is not None:
        same_device = (
            device_id is not None
            and token.device_hash is not None
            and token.device_hash == device_hash(device_id)
        )
        recently = now - token.revoked_at < timedelta(seconds=settings.refresh_reuse_grace_seconds)
        # Only a token replaced by normal rotation qualifies: never one ended by logout or
        # by "revoke all" (theft detection), and never from before a token_version bump.
        rotated = token.revoked_reason == "rotated" and token.token_version == user.token_version
        if token.revoked_reason == "revoked_all" or token.token_version < user.token_version:
            # Already ended by "revoke all" (password reset, theft detection) or from before a
            # token_version bump: every session it could reach is dead. Revoking again would
            # only end the sessions the user started since, e.g. right after a reset.
            raise Unauthorized(_SESSION_ENDED, code="session_expired")
        if same_device and recently and rotated:
            # Two tabs on the same device refreshed at once: not theft. Start a sibling
            # session in the same chain instead of ending every session.
            _ensure_active(user)
            access, expires, new_raw = await issue_session(
                session, user, device_id, token.session_started_at
            )
            return user, access, expires, new_raw
        # A rotated or logged-out token from the current token_version was replayed: assume
        # theft and end every session for this user.
        await revoke_all_sessions(session, user)
        await session.commit()
        raise Unauthorized(_SESSION_ENDED, code="session_expired")

    session_age = now - token.session_started_at
    if token.expires_at <= now or session_age > timedelta(days=settings.session_max_days):
        raise Unauthorized(_SESSION_ENDED, code="session_expired")
    _ensure_active(user)
    if token.token_version != user.token_version:
        raise Unauthorized(_SESSION_ENDED, code="session_expired")
    token.revoked_at = now
    token.revoked_reason = "rotated"
    access, expires, new_raw = await issue_session(
        session, user, device_id, token.session_started_at
    )
    return user, access, expires, new_raw


async def revoke_refresh_token(session: AsyncSession, raw: str) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == sha256_hex(raw), RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now(), revoked_reason="logout")
    )


async def revoke_all_sessions(session: AsyncSession, user: User) -> None:
    """End every session, including access tokens already issued (via token_version)."""
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now(), revoked_reason="revoked_all")
    )
    user.token_version += 1
    await session.flush()


async def purge_expired_records(session: AsyncSession) -> None:
    """Data retention (DPDP): drop OTPs after a day and dead sessions after 30 days."""
    now = _now()
    await session.execute(delete(PhoneOtp).where(PhoneOtp.created_at < now - timedelta(days=1)))
    await session.execute(
        delete(RefreshToken).where(
            or_(
                RefreshToken.expires_at < now - timedelta(days=30),
                RefreshToken.revoked_at < now - timedelta(days=30),
            )
        )
    )
    # M6B: drop verification tokens once used or expired (a day's grace for debugging).
    await session.execute(
        delete(EmailVerification).where(
            or_(
                EmailVerification.expires_at < now - timedelta(days=1),
                EmailVerification.consumed_at < now - timedelta(days=1),
            )
        )
    )


# --------------------------------------------------- dependencies

_bearer = HTTPBearer(auto_error=False)


async def current_user(
    session: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None:
        raise Unauthorized("Please log in.", code="not_authenticated")
    try:
        claims = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(claims["sub"])
        token_version = int(claims.get("ver", -1))
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError) as exc:
        raise Unauthorized("Please log in again.", code="invalid_token") from exc
    user = await session.get(User, user_id)
    if user is None or user.token_version != token_version:
        raise Unauthorized("Please log in again.", code="invalid_token")
    _ensure_active(user)
    return user


CurrentUser = Annotated[User, Depends(current_user)]


async def optional_user(
    session: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User | None:
    """The signed-in user, or None for a visitor. A bad token is still 401 (as everywhere)."""
    if credentials is None:
        return None
    return await current_user(session, credentials)


OptionalUser = Annotated[User | None, Depends(optional_user)]


async def require_onboarded(
    user: CurrentUser, session: Annotated[AsyncSession, Depends(get_session)]
) -> User:
    """For actions that need an adult, consenting user with a verified phone (e.g. reporting)."""
    if not (await onboarding_status(session, user)).complete:
        raise Forbidden("Please finish setting up your account first.", code="onboarding_required")
    return user


OnboardedUser = Annotated[User, Depends(require_onboarded)]


def require_role(*roles: Role):  # type: ignore[no-untyped-def]
    async def check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise Forbidden("You don't have permission to do this.", code="forbidden")
        return user

    return check


async def set_role(
    session: AsyncSession,
    user: User,
    role: Role,
    *,
    actor_id: uuid.UUID | None = None,
    reason: str,
    operator: str | None = None,
) -> bool:
    """Change a user's role (M3 D43: only the CLI calls this; there is no HTTP route). Writes
    ``audit_log`` (``role.changed``) and bumps ``token_version``, so access tokens issued with the
    old role stop working at once. Returns False (and writes nothing) when the role is unchanged.
    The caller commits."""
    reason = reason.strip()
    if not reason:
        raise ValueError("a reason is required")
    operator = operator.strip() if operator else None
    old = user.role
    if old == role:
        return False
    user.role = role
    user.token_version += 1
    record_audit(
        session,
        entity_type="user",
        entity_id=str(user.id),
        action="role.changed",
        actor_id=actor_id,
        old_value={"role": old.value},
        # Who ran the command (the CLI has no signed-in actor, so ``actor_id`` stays null).
        new_value={"role": role.value, **({"operator": operator} if operator else {})},
        reason=reason,
    )
    await session.flush()
    return True


# Moderators and admins (M3 D43, Q34): photo and comment report review.
ReviewerUser = Annotated[User, Depends(require_role(Role.MODERATOR, Role.ADMIN))]
# Admins only (M4 scoring admin endpoints; moderators get 403).
AdminUser = Annotated[User, Depends(require_role(Role.ADMIN))]


def device_id_header(
    x_device_id: Annotated[str | None, Header(max_length=100)] = None,
) -> str | None:
    return x_device_id or None


DeviceId = Annotated[str | None, Depends(device_id_header)]


# --------------------------------------------------- profile


async def update_profile(session: AsyncSession, user: User, data: ProfileUpdate) -> User:
    if data.handle is not None and data.handle != user.handle:
        if await _handle_taken(session, data.handle, exclude=user.id):
            raise Conflict("That handle is taken. Please choose another.", code="handle_taken")
        user.handle = data.handle
    if data.display_name is not None:
        user.display_name = data.display_name
    if data.area is not None:
        user.area = data.area or None
    if data.bio is not None:
        user.bio = data.bio or None
    try:
        await session.flush()
    except IntegrityError as exc:
        raise _unique_violation(exc) from exc
    return user


# --------------------------------------------------- phone verification


def normalize_phone(raw: str) -> str:
    """Return the E.164 form of an Indian mobile number, or raise."""
    region = get_settings().default_phone_region
    try:
        parsed = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException as exc:
        raise AppError("Please enter a valid Indian mobile number.", code="invalid_phone") from exc
    if (
        not phonenumbers.is_valid_number(parsed)
        or phonenumbers.region_code_for_number(parsed) != region
        or phonenumbers.number_type(parsed) not in _MOBILE_TYPES
    ):
        raise AppError("Please enter a valid Indian mobile number.", code="invalid_phone")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


async def _phone_history_owner(session: AsyncSession, phone: str) -> uuid.UUID | None:
    return await session.scalar(
        select(PhoneHistory.user_id).where(PhoneHistory.phone_hash == phone_hash(phone))
    )


def _otp_hash(otp_id: uuid.UUID, code: str) -> str:
    return keyed_hash("otp", str(otp_id), code)


def _reset_otp_hash(otp_id: uuid.UUID, code: str) -> str:
    # A different hash purpose as well as a different row purpose: a phone-verify code can
    # never match a reset row, and vice versa.
    return keyed_hash("otp_password_reset", str(otp_id), code)


async def start_phone_verification(
    session: AsyncSession, user: User, raw_phone: str, sms: SmsProvider
) -> PhoneStartResponse:
    """Send a code. The response is identical whether or not the number is already in use,
    so this can't be used to find out who is on Good Deeds."""
    limits = await load_limits(session)
    if user.phone_verified_at is not None:
        raise Conflict(
            "Your number is already verified. Contact support to change it.",
            code="phone_already_verified",
        )
    phone = normalize_phone(raw_phone)

    # Rate limits come first, before anything about the number is looked up.
    now = _now()
    hour_ago = now - timedelta(hours=1)
    count, latest = (
        await session.execute(
            select(func.count(), func.max(PhoneOtp.created_at)).where(
                PhoneOtp.user_id == user.id,
                PhoneOtp.purpose == OtpPurpose.PHONE_VERIFY,
                PhoneOtp.created_at > hour_ago,
            )
        )
    ).one()
    # Password reset codes have their own limits (request_password_reset).
    per_phone = await session.scalar(
        select(func.count()).where(
            PhoneOtp.phone_e164 == phone,
            PhoneOtp.purpose == OtpPurpose.PHONE_VERIFY,
            PhoneOtp.created_at > hour_ago,
        )
    )
    if count >= limits.otp_max_per_hour or (per_phone or 0) >= limits.otp_max_per_hour:
        raise TooManyRequests(
            "Too many codes requested. Please try again in an hour.", code="otp_rate_limited"
        )
    if latest is not None and (now - latest).total_seconds() < limits.otp_resend_seconds:
        raise TooManyRequests(
            "Please wait a few seconds before requesting another code.",
            code="otp_resend_too_soon",
        )

    owner = await _phone_history_owner(session, phone)
    taken = owner is not None and owner != user.id
    code = f"{secrets.randbelow(1_000_000):06d}"
    otp = PhoneOtp(
        id=uuid.uuid4(),
        user_id=user.id,
        phone_e164=phone,
        expires_at=now + timedelta(minutes=limits.otp_ttl_minutes),
        # A taken number gets a row (so limits still apply) whose hash matches no code.
        code_hash=new_opaque_token() if taken else "",
    )
    if not taken:
        otp.code_hash = _otp_hash(otp.id, code)
    session.add(otp)
    await session.flush()
    if taken:
        await sms.send(
            phone,
            "Someone tried to add this number to a Good Deeds account. It is already linked "
            "to an account, so no code was sent. If this wasn't you, you can ignore this.",
        )
    else:
        await sms.send(
            phone,
            f"Your Good Deeds code is {code}. It expires in {limits.otp_ttl_minutes} "
            "minutes. Never share this code.",
        )
    return PhoneStartResponse(
        phone_e164=phone,
        expires_at=otp.expires_at,
        resend_after_seconds=limits.otp_resend_seconds,
    )


async def confirm_phone(session: AsyncSession, user: User, raw_phone: str, code: str) -> None:
    limits = await load_limits(session)
    if user.phone_verified_at is not None:
        raise Conflict(
            "Your number is already verified. Contact support to change it.",
            code="phone_already_verified",
        )
    phone = normalize_phone(raw_phone)
    otp = await session.scalar(
        select(PhoneOtp)
        .where(
            PhoneOtp.user_id == user.id,
            PhoneOtp.phone_e164 == phone,
            PhoneOtp.purpose == OtpPurpose.PHONE_VERIFY,
            PhoneOtp.consumed_at.is_(None),
            PhoneOtp.expires_at > _now(),
        )
        .order_by(PhoneOtp.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if otp is None:
        raise AppError("This code has expired. Please request a new one.", code="otp_expired")
    if otp.attempts >= limits.otp_max_attempts:
        raise TooManyRequests(
            "Too many wrong attempts. Please request a new code.", code="otp_locked"
        )
    otp.attempts += 1
    if not constant_time_equal(otp.code_hash, _otp_hash(otp.id, code)):
        await session.commit()  # keep the attempt count even though we reject
        raise AppError("That code is not correct.", code="otp_incorrect")

    owner = await _phone_history_owner(session, phone)
    if owner is not None and owner != user.id:
        raise Conflict("This number is linked to another account.", code="phone_taken")
    otp.consumed_at = _now()
    user.phone_e164 = phone
    user.phone_verified_at = _now()
    if owner is None:
        session.add(PhoneHistory(phone_hash=phone_hash(phone), user_id=user.id))
    emit(session, PhoneVerified(user_id=user.id))
    try:
        await session.flush()
    except IntegrityError as exc:  # another account verified it at the same moment
        raise Conflict("This number is linked to another account.", code="phone_taken") from exc


# --------------------------------------------------- forgot password


@dataclass(frozen=True)
class OutgoingSms:
    phone_e164: str
    message: str


_RESET_CODE_INVALID = "That code is not correct or has expired. Please request a new one."


async def _retire_reset_codes(session: AsyncSession, user_id: uuid.UUID, now: datetime) -> None:
    await session.execute(
        update(PhoneOtp)
        .where(
            PhoneOtp.user_id == user_id,
            PhoneOtp.purpose == OtpPurpose.PASSWORD_RESET,
            PhoneOtp.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )


async def _reset_eligible_user(session: AsyncSession, phone: str) -> User | None:
    """The account whose current verified phone is ``phone``, if it has a password and is
    active. Anything else is treated exactly like an unknown number."""
    user = await session.scalar(select(User).where(User.phone_e164 == phone))
    if (
        user is None
        or user.phone_verified_at is None
        or user.password_hash is None
        or user.status != UserStatus.ACTIVE
    ):
        return None
    return user


async def request_password_reset(session: AsyncSession, phone: str) -> OutgoingSms | None:
    """Issue a reset code for ``phone`` (already normalised) and return the SMS to send, or
    None. The caller answers the same way either way, so this never reveals whether an
    account exists; the queries run are the same whether or not one does."""
    limits = await load_limits(session)
    now = _now()
    # Quietly skip sending past the per-number SMS budget (the caller still says "sent").
    count, latest = (
        await session.execute(
            select(func.count(), func.max(PhoneOtp.created_at)).where(
                PhoneOtp.phone_e164 == phone,
                PhoneOtp.purpose == OtpPurpose.PASSWORD_RESET,
                PhoneOtp.created_at > now - timedelta(hours=1),
            )
        )
    ).one()
    user = await _reset_eligible_user(session, phone)
    too_soon = latest is not None and (now - latest).total_seconds() < limits.otp_resend_seconds
    if user is None or count >= limits.otp_max_per_hour or too_soon:
        return None

    # A new code retires any older live one, so only the latest code SMSed can be used.
    await _retire_reset_codes(session, user.id, now)
    code = f"{secrets.randbelow(1_000_000):06d}"
    otp = PhoneOtp(
        id=uuid.uuid4(),
        user_id=user.id,
        purpose=OtpPurpose.PASSWORD_RESET,
        phone_e164=phone,
        expires_at=now + timedelta(minutes=limits.otp_ttl_minutes),
    )
    otp.code_hash = _reset_otp_hash(otp.id, code)
    session.add(otp)
    await session.flush()
    return OutgoingSms(
        phone,
        f"Your Good Deeds password reset code is {code}. It expires in "
        f"{limits.otp_ttl_minutes} minutes. Never share this code.",
    )


async def reset_password(session: AsyncSession, phone: str, code: str, new_password: str) -> None:
    """Set a new password with a reset code sent to the account's verified phone.

    Ends every session (refresh tokens revoked, access tokens dead via token_version). A wrong,
    expired, used or exhausted code and an ineligible number all raise the same error.
    """
    limits = await load_limits(session)
    invalid = AppError(_RESET_CODE_INVALID, code="otp_incorrect")
    user = await _reset_eligible_user(session, phone)
    otp = None
    if user is not None:
        # At most one live code: requesting a new one retires the older ones.
        otp = await session.scalar(
            select(PhoneOtp)
            .where(
                PhoneOtp.user_id == user.id,
                PhoneOtp.phone_e164 == phone,
                PhoneOtp.purpose == OtpPurpose.PASSWORD_RESET,
                PhoneOtp.consumed_at.is_(None),
                PhoneOtp.expires_at > _now(),
            )
            .order_by(PhoneOtp.created_at.desc())
            .limit(1)
            .with_for_update()
        )
    if user is None or otp is None or otp.attempts >= limits.otp_max_attempts:
        raise invalid
    otp.attempts += 1
    if not constant_time_equal(otp.code_hash, _reset_otp_hash(otp.id, code)):
        await session.commit()  # keep the attempt count even though we reject
        raise invalid

    await _retire_reset_codes(session, user.id, _now())
    user.password_hash = await hash_password(new_password)
    await revoke_all_sessions(session, user)
    record_audit(
        session,
        entity_type="user",
        entity_id=str(user.id),
        action="user.password_reset",
        actor_id=user.id,
        new_value={"method": "phone_otp", "sessions_revoked": True},
    )
    emit(session, PasswordChanged(user_id=user.id, method="phone_otp", changed_at=_now()))
    await session.flush()


# --------------------------------------------------- email verification (M6B)


@dataclass(frozen=True)
class EmailRecipient:
    """A user's email and status, for the notifications send job (M6B)."""

    address: str
    verified: bool
    active: bool


async def email_recipient(session: AsyncSession, user_id: uuid.UUID) -> "EmailRecipient | None":
    """The account's email, whether it is verified, and whether the account is active. None when
    there is no email on file."""
    row = (
        await session.execute(
            select(User.email, User.email_verified_at, User.status).where(User.id == user_id)
        )
    ).first()
    if row is None or not row.email:
        return None
    return EmailRecipient(
        address=row.email,
        verified=row.email_verified_at is not None,
        active=row.status == UserStatus.ACTIVE,
    )


def _email_verify_hash(token: str) -> str:
    # High-entropy token; domain-separated so it never collides with another token store.
    return sha256_hex(f"email_verify\x1f{token}")


async def issue_email_verification(session: AsyncSession, user_id: uuid.UUID) -> str | None:
    """Mint a single-use verification token (returns the plaintext) and store only its hash,
    with a TTL from config; supersedes this user's older unused tokens. None when the account has
    no email or is already verified."""
    recip = await email_recipient(session, user_id)
    if recip is None or recip.verified:
        return None
    limits = await load_limits(session)
    token = new_opaque_token()
    await session.execute(
        delete(EmailVerification).where(
            EmailVerification.user_id == user_id, EmailVerification.consumed_at.is_(None)
        )
    )
    session.add(
        EmailVerification(
            user_id=user_id,
            token_hash=_email_verify_hash(token),
            expires_at=_now() + timedelta(hours=limits.email_verification.ttl_hours),
        )
    )
    await session.flush()
    return token


async def verify_email(session: AsyncSession, token: str) -> bool:
    """Consume a verification token and mark the account verified. False for an unknown, expired
    or already-used token; True for a valid token (also if the account was already verified)."""
    if not token:
        return False
    row = await session.scalar(
        select(EmailVerification)
        .where(EmailVerification.token_hash == _email_verify_hash(token))
        .with_for_update()
    )
    now = _now()
    if row is None or row.consumed_at is not None or row.expires_at <= now:
        return False
    row.consumed_at = now
    user = await session.get(User, row.user_id)
    if user is None:
        return False
    if user.email_verified_at is None:
        user.email_verified_at = now
    await session.flush()
    return True


async def request_email_verification(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Ask for a (re)send of the verification email. No-op (returns False) if the account has no
    email or is already verified. Rate-limited at the endpoint."""
    recip = await email_recipient(session, user_id)
    if recip is None or recip.verified:
        return False
    emit(session, EmailVerificationRequested(user_id=user_id))
    await session.flush()
    return True


# --------------------------------------------------- QR codes


async def _qr_config(session: AsyncSession) -> _qr.QrConfig:
    _, config = await load(session, _qr.QrConfig)
    return config


async def qr_code(session: AsyncSession, user: User, now: float | None = None) -> QrCodeResponse:
    if not (await onboarding_status(session, user)).complete:
        raise Forbidden(
            "Finish setting up your account to get your QR code.", code="onboarding_required"
        )
    code = await _ensure_doer_code(session, user)
    if code.revoked_at is not None:
        raise Forbidden("Your QR code is disabled. Contact support.", code="qr_revoked")
    config = await _qr_config(session)
    now = time.time() if now is None else now
    window = _qr.current_window(config.window_seconds, now)
    token = _qr.make_token(code.short_id, code.key_version, window)
    next_window_start = (window + 1) * config.window_seconds
    expiry = _qr.window_expiry(window, config.window_seconds, config.grace_windows)
    return QrCodeResponse(
        short_id=code.short_id,
        display_id=_qr.SHORT_ID_PREFIX + code.short_id,
        token=token,
        manual_code=_qr.manual_code(code.short_id, code.key_version, window),
        scan_url=f"{get_settings().web_base_url.rstrip('/')}/scan/{token}",
        expires_at=datetime.fromtimestamp(expiry, UTC),
        refresh_after_seconds=max(1, int(next_window_start - now)),
        window_seconds=config.window_seconds,
    )


async def rotate_qr_key(session: AsyncSession, user: User) -> None:
    """Invalidate every QR token and manual code issued so far (e.g. after a screenshot
    was shared)."""
    code = await _ensure_doer_code(session, user)
    code.key_version += 1
    await session.flush()


@dataclass(frozen=True)
class ResolvedDoer:
    """The doer behind a QR token or manual code, plus the window the proof was minted in
    (deeds makes each (doer, window, witness) single-use)."""

    user_id: uuid.UUID
    handle: str
    display_name: str
    window: int
    short_id: str
    # The doer's live profile-picture reference (M6A D124: matched doer on Record a deed).
    avatar_ref: str | None = None


async def _active_doer(session: AsyncSession, short_id: str) -> tuple[DoerCode, User] | None:
    """A doer must be a fully onboarded account: adult, consenting, with a verified phone."""
    code = await session.scalar(select(DoerCode).where(DoerCode.short_id == short_id))
    if code is None or code.revoked_at is not None:
        return None
    user = await session.get(User, code.user_id)
    if user is None or user.status != UserStatus.ACTIVE:
        return None
    if not (await onboarding_status(session, user)).complete:
        return None
    return code, user


def _resolved(code: DoerCode, user: User, window: int) -> ResolvedDoer:
    return ResolvedDoer(
        user_id=user.id,
        handle=user.handle,
        display_name=user.display_name,
        window=window,
        short_id=code.short_id,
        avatar_ref=user.avatar_ref if user.status == UserStatus.ACTIVE else None,
    )


async def resolve_qr_token(
    session: AsyncSession, token: str, now: float | None = None
) -> ResolvedDoer:
    """The doer behind a scanned QR token. Raises NotFound(code="qr_invalid") if the token
    is malformed, expired, signed with an old key, or the doer can't be verified."""
    config = await _qr_config(session)
    parsed = _qr.parse_token(token)
    found = await _active_doer(session, parsed.short_id) if parsed else None
    if (
        parsed is None
        or found is None
        or not _qr.signature_valid(
            parsed, found[0].key_version, config.window_seconds, config.grace_windows, now
        )
    ):
        raise NotFound(
            "This QR code is not valid or has expired. Ask them to show it again.",
            code="qr_invalid",
        )
    return _resolved(found[0], found[1], parsed.window)


# --------------------------------------------------- M7B in-person invite QR


async def invite_qr(
    session: AsyncSession, user: User, now: float | None = None
) -> InviteQrResponse:
    """The inviter's rotating in-person invite QR (M7B). A stranger's camera opens
    ``{web}/invite/{token}`` to register. Reuses the 30s rotation with the ``invite-qr`` purpose."""
    config = await _invite_qr_config(session)
    if not config.enabled:
        raise Forbidden("In-person invites aren't available right now.", code="invite_qr_disabled")
    if not (await onboarding_status(session, user)).complete:
        raise Forbidden(
            "Finish setting up your account to invite people.", code="onboarding_required"
        )
    code = await _ensure_doer_code(session, user)
    if code.revoked_at is not None:
        raise Forbidden("Your code is disabled. Contact support.", code="qr_revoked")
    now = time.time() if now is None else now
    window = _qr.current_window(config.window_seconds, now)
    token = _qr.make_token(code.short_id, code.key_version, window, purpose="invite-qr")
    next_window_start = (window + 1) * config.window_seconds
    expiry = _qr.window_expiry(window, config.window_seconds, config.grace_windows)
    base = get_settings().web_base_url.rstrip("/")
    return InviteQrResponse(
        token=token,
        scan_url=f"{base}/invite/{token}",
        expires_at=datetime.fromtimestamp(expiry, UTC),
        refresh_after_seconds=max(1, int(next_window_start - now)),
        window_seconds=config.window_seconds,
    )


async def _invite_qr_config(session: AsyncSession) -> _qr.InviteQrConfig:
    _, config = await load(session, _qr.InviteQrConfig)
    return config


async def resolve_invite_token(
    session: AsyncSession, token: str | None, now: float | None = None
) -> tuple[uuid.UUID, int] | None:
    """The inviter id + token window behind a scanned invite-QR token, or None if it is
    invalid/expired, signed with an old key, the feature is off, or the inviter isn't onboarded."""
    if not token:
        return None
    config = await _invite_qr_config(session)
    if not config.enabled:
        return None
    parsed = _qr.parse_token(token)
    if parsed is None:
        return None
    found = await _active_doer(session, parsed.short_id)
    if found is None:
        return None
    code, user = found
    if not _qr.signature_valid(
        parsed,
        code.key_version,
        config.window_seconds,
        config.grace_windows,
        now,
        purpose="invite-qr",
    ):
        return None
    return user.id, parsed.window


async def invite_preview(session: AsyncSession, token: str) -> ReferralPreview | None:
    """Who invited you, for the public /invite/{token} registration page (M7B), or None."""
    resolved = await resolve_invite_token(session, token)
    if resolved is None:
        return None
    inviter_id, _ = resolved
    user = await session.get(User, inviter_id)
    assert user is not None
    return ReferralPreview(handle=user.handle, display_name=user.display_name)


async def _capture_invite(
    session: AsyncSession, invitee_id: uuid.UUID, invite_token: str | None
) -> bool:
    """M7B: consume the invite-QR token-window exactly once and record an in-person (``qr``)
    referral. Returns True if captured. An invalid/expired/already-consumed token is ignored (the
    account still registers, just unlinked) — the token-window is single-use and replay-proof."""
    resolved = await resolve_invite_token(session, invite_token)
    if resolved is None:
        return False
    inviter_id, window = resolved
    if inviter_id == invitee_id:
        return False
    result = await session.execute(
        insert(InviteConsumption)
        .values(inviter_user_id=inviter_id, window=window, invitee_user_id=invitee_id)
        .on_conflict_do_nothing(index_elements=["inviter_user_id", "window"])
        .returning(InviteConsumption.id)
    )
    if result.scalar_one_or_none() is None:
        return False  # this token-window was already used — reject the replay, keep the account
    emit(
        session,
        MemberReferred(inviter_user_id=inviter_id, invitee_user_id=invitee_id, source="qr"),
    )
    return True


def normalize_short_id(raw: str) -> str | None:
    """Canonical form of a user-typed short ID ('gd-7k3m 9q0' -> '7K3M9Q0'), or None if it is
    malformed. Pure: it never looks anything up, so callers may use it for rate-limit keys
    before any lookup."""
    return _qr.normalize_short_id(raw)


# Compared against when a typed ID is unknown, so the hashing work (and timing) is the same.
_DUMMY_SHORT_ID = "0" * _qr.SHORT_ID_LENGTH


async def resolve_manual_code(
    session: AsyncSession, raw_short_id: str, code: str, now: float | None = None
) -> ResolvedDoer:
    """The doer behind a typed short ID plus the 6-digit code shown under their QR code.

    The static short ID alone never resolves (M1 review H3). The code is checked against
    every accepted window. An unknown ID and a wrong code raise the same
    NotFound(code="doer_code_invalid").
    """
    config = await _qr_config(session)
    short_id = _qr.normalize_short_id(raw_short_id)
    found = await _active_doer(session, short_id) if short_id else None
    target, key_version = (
        (found[0].short_id, found[0].key_version) if found else (_DUMMY_SHORT_ID, 1)
    )
    typed = code.strip()
    matched: int | None = None
    for window in _qr.accepted_windows(config.window_seconds, config.grace_windows, now):
        if constant_time_equal(_qr.manual_code(target, key_version, window), typed):
            matched = window
    if found is None or matched is None:
        raise NotFound(
            "That ID and code don't match. Check both and try again.",
            code="doer_code_invalid",
        )
    return _resolved(found[0], found[1], matched)
