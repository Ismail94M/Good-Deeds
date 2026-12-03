import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.modules.identity.models import Role

RESERVED_HANDLES = frozenset(
    {
        "admin",
        "api",
        "app",
        "gooddeeds",
        "help",
        "login",
        "logout",
        "me",
        "moderator",
        "root",
        "settings",
        "signup",
        "support",
        "system",
    }
)


def _safe_text(value: str) -> str:
    """PT-002: reject text that would blow up later (a NUL byte Postgres refuses, or a lone
    UTF-16 surrogate that can't encode to UTF-8), so these become a clean 422 not a 500."""
    if "\x00" in value:
        raise ValueError("must not contain NUL characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("must be valid Unicode text") from exc
    return value


def _check_handle(value: str) -> str:
    value = value.lower()
    if value in RESERVED_HANDLES:
        raise ValueError("This handle is reserved")
    if value.startswith(".") or value.endswith(".") or ".." in value:
        raise ValueError("Dots can't be at the start, end, or next to each other")
    return value


Handle = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=30, pattern=r"^[A-Za-z0-9_.]+$"
    ),
    AfterValidator(_check_handle),
]
DisplayName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=60),
    AfterValidator(_safe_text),
]
Password = Annotated[
    str, StringConstraints(min_length=10, max_length=128), AfterValidator(_safe_text)
]
# PT-002: an email that passes format checks but carries a NUL / lone surrogate still 422s here.
SafeEmail = Annotated[EmailStr, AfterValidator(_safe_text)]


class AgeAndConsent(BaseModel):
    date_of_birth: date
    accept_terms: Literal[True] = Field(description="Must be true")
    accept_privacy: Literal[True] = Field(description="Must be true")


# M7A: an inviter's handle passed at sign-up (/join?ref=<handle>). Permissive on purpose — an
# unknown or malformed ref is ignored, never a sign-up error (the response stays neutral).
Ref = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=30),
    AfterValidator(_safe_text),
]


# M7B: the raw rotating invite-QR token scanned in person (/invite/{token}). Permissive; an
# invalid/expired/consumed token is ignored (the account still registers, just unlinked).
InviteToken = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=64),
    AfterValidator(_safe_text),
]


class SignupRequest(AgeAndConsent):
    email: SafeEmail
    password: Password
    display_name: DisplayName
    handle: Handle
    ref: Ref | None = None
    invite_token: InviteToken | None = None


class LoginRequest(BaseModel):
    email: SafeEmail
    password: Annotated[
        str, StringConstraints(min_length=1, max_length=128), AfterValidator(_safe_text)
    ]


class OAuthLoginRequest(BaseModel):
    token: Annotated[str, StringConstraints(min_length=10, max_length=8192)]
    # M7A: an inviter's handle when a new account is created from this sign-in.
    ref: Ref | None = None
    # M7B: an in-person invite-QR token when a new account is created from this sign-in.
    invite_token: InviteToken | None = None


class InviteQrResponse(BaseModel):
    """M7B: the inviter's rotating in-person invite QR (reuses the 30s rotation)."""

    token: str
    # {web}/invite/{token} — what the stranger's camera opens.
    scan_url: str
    expires_at: datetime
    refresh_after_seconds: int
    window_seconds: int


class ReferralLink(BaseModel):
    """My shareable invite (M7A): the code is my handle; the URL opens sign-up pre-filled."""

    code: str
    url: str


class ReferralPreview(BaseModel):
    """Who invited you (M7A): the inviter's public name only, for the join screen."""

    handle: str
    display_name: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime


class OnboardingStatus(BaseModel):
    adult: bool
    consents: bool
    phone: bool
    complete: bool


class Me(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str | None
    # M6B: whether the email address has been verified (gates non-transactional email).
    email_verified: bool
    display_name: str
    handle: str
    city: str
    area: str | None
    bio: str | None
    phone_e164: str | None
    role: Role
    short_id: str | None
    created_at: datetime
    onboarding: OnboardingStatus
    # The opaque reference of my live profile picture (M6A D117), never a URL; null for none.
    avatar: str | None = None


class PublicProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    handle: str
    display_name: str
    city: str
    area: str | None
    bio: str | None
    joined_at: datetime
    # Profile-picture reference: signed-in viewers only, null when signed out (D119).
    avatar: str | None = None


class UserSummary(BaseModel):
    """The public name of a user, for showing a reporter or doer on a deed, plus the opaque
    reference of their live profile picture (M6A D117): never a URL, and None for no picture or
    an account that isn't active (D122). Public (signed-out) responses must not pass it on."""

    handle: str
    display_name: str
    avatar_ref: str | None = None


class ProfileUpdate(BaseModel):
    display_name: DisplayName | None = None
    handle: Handle | None = None
    area: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, max_length=80), AfterValidator(_safe_text)
        ]
        | None
    ) = None
    bio: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, max_length=280),
            AfterValidator(_safe_text),
        ]
        | None
    ) = None


class PhoneStartRequest(BaseModel):
    phone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=6, max_length=25)]


class PhoneVerifyRequest(PhoneStartRequest):
    code: Annotated[str, StringConstraints(pattern=r"^\d{6}$")]


class PasswordForgotRequest(PhoneStartRequest):
    pass


class PasswordForgotResponse(BaseModel):
    """Identical for every valid-format number, whether or not a code went out."""

    sent: Literal[True] = True
    # identity.otp_resend_seconds, so the "resend" countdown follows config.
    resend_after_seconds: int


class PasswordResetRequest(PhoneVerifyRequest):
    new_password: Password


class PasswordResetResponse(BaseModel):
    reset: Literal[True] = True


class SignupResponse(BaseModel):
    """Neutral sign-up result (PT-003): identical whether or not the email already has an
    account, and it never starts a session (sign-up is verify-first)."""

    detail: str = (
        "If this email can be used, we've sent a message with the next step. "
        "Please check your inbox."
    )


class EmailVerifyRequest(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class EmailVerifyResponse(BaseModel):
    """Neutral: the same shape whether the token was valid or not (no account disclosure)."""

    verified: bool


class EmailVerifyResendResponse(BaseModel):
    """Neutral: ``true`` whenever the request was accepted; never reveals whether a mail went
    out (already-verified or no-email accounts answer the same)."""

    requested: Literal[True] = True


class PhoneStartResponse(BaseModel):
    phone_e164: str
    expires_at: datetime
    resend_after_seconds: int


class QrCodeResponse(BaseModel):
    short_id: str
    display_id: str
    token: str
    # 6 digits to type next to the short ID; same window and expiry as the token.
    manual_code: str
    scan_url: str
    expires_at: datetime
    refresh_after_seconds: int
    # The ``qr`` namespace's window length, so the countdown bar and "Changes every 30 s" copy
    # follow config (docs/M2-DESIGN.md §3.2 #12).
    window_seconds: int


class AuthConfig(BaseModel):
    google_client_id: str | None
    facebook_app_id: str | None
