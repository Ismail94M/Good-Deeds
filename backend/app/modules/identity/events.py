import uuid
from datetime import datetime
from typing import Literal

from app.core.events import DomainEvent


class UserRegistered(DomainEvent):
    event_type = "identity.user_registered"
    user_id: uuid.UUID
    method: str  # "password" | "google" | "facebook"


class MemberReferred(DomainEvent):
    """A new member signed up via another member's invite — a shared handle link (``source="link"``,
    M7A) or an in-person QR scan (``source="qr"``, M7B). deeds records the inviter→invitee link; a
    link referral is active immediately, a QR referral awaits the inviter's confirmation. No PII —
    ids only. ``source`` defaults to ``link`` so older events still load."""

    event_type = "identity.member_referred"
    inviter_user_id: uuid.UUID
    invitee_user_id: uuid.UUID
    source: Literal["link", "qr"] = "link"


class PhoneVerified(DomainEvent):
    event_type = "identity.phone_verified"
    user_id: uuid.UUID


class PasswordChanged(DomainEvent):
    """The account's password was changed (M6A A26): an in-app "Your password was changed" row
    now, the email in M6B. ``method`` is how: ``phone_otp`` (forgot-password reset)."""

    event_type = "identity.password_changed"
    user_id: uuid.UUID
    method: str
    # When it changed (added with a default, so older events still load).
    changed_at: datetime | None = None


class EmailVerificationRequested(DomainEvent):
    """Send this account a verification email (M6B D140). Emitted on password sign-up and on an
    explicit resend. notifications enqueues an account-safety email; the send job mints the
    single-use token at send time (so no plaintext token is stored)."""

    event_type = "identity.email_verification_requested"
    user_id: uuid.UUID


class SignupAttemptedForExistingEmail(DomainEvent):
    """A password sign-up used an email that already has an account (PT-003). The HTTP response
    is neutral; the existing owner is told out-of-band by email. ``user_id`` is the existing
    account's owner, never disclosed to the caller."""

    event_type = "identity.signup_attempted_for_existing_email"
    user_id: uuid.UUID


class UserAnonymised(DomainEvent):
    """The account was deleted and anonymised (M2 D8). Class only in M6A: it gets an emitter
    when account deletion is built, and then media removes the picture and notifications the
    person's rows (D115, D122)."""

    event_type = "identity.user_anonymised"
    user_id: uuid.UUID
