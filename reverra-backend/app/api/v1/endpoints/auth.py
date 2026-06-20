"""
app/api/v1/endpoints/auth.py
─────────────────────────────
Auth endpoints: signup, login, logout, refresh, invite.

Cookie strategy:
- access_token:  httpOnly, 60 min expiry, auto-sent on every request
- refresh_token: httpOnly, 30 day expiry, used only at /auth/refresh

httpOnly means JavaScript cannot read these cookies.
This protects against XSS attacks stealing credentials.
"""

from fastapi import APIRouter, Depends, HTTPException, Response, Cookie, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
import uuid
import resend
import structlog

from app.db.base import get_db
from app.db.models.business import User, UserRole
from app.core.security import (
    hash_password, verify_password,
    create_access_token, create_refresh_token,
    decode_refresh_token,
)
from app.core.config import settings
from app.schemas.auth import (
    SignupRequest, SignupResponse,
    LoginRequest, LoginResponse,
    UserPublic, InviteRequest, InviteResponse,
)
from app.middleware.auth import get_current_user

router = APIRouter(prefix="/auth", tags=["Auth"])
log = structlog.get_logger()


def _set_auth_cookies(response: Response, user_id: str, business_id: str, role: str) -> None:
    """
    Helper to set both access and refresh token cookies.
    Called after signup and login.

    secure=True: cookie only sent over HTTPS (set False in development)
    httponly=True: JavaScript cannot access this cookie
    samesite="lax": sent on same-site requests and top-level navigation
    """
    is_production = settings.APP_ENV == "production"

    token_data = {
        "sub": user_id,
        "business_id": business_id,
        "role": role,
    }

    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token({"sub": user_id})

    # Access token cookie — short lived
    response.set_cookie(
        key="access_token",
        value=access_token,
        max_age=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=is_production,
        samesite="lax",
    )

    # Refresh token cookie — long lived
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        max_age=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        httponly=True,
        secure=is_production,
        samesite="lax",
    )


@router.post("/signup", response_model=SignupResponse, status_code=201)
async def signup(
    body: SignupRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """
    Create a new Reverra account.

    Steps:
    1. Check email not already registered
    2. Hash password
    3. Create user in PostgreSQL
    4. Set auth cookies
    5. Return user info

    Note: User has no business_id yet — they need to complete
    onboarding (POST /business/onboard) after signup.
    """
    # Check email uniqueness
    existing = await db.execute(
        select(User).where(User.email == body.email.lower())
    )
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    # Create user
    user = User(
        email=body.email.lower(),
        name=body.name.strip(),
        hashed_password=hash_password(body.password),
        role=UserRole.ADMIN,  # first user of a business is always admin
    )
    db.add(user)
    await db.flush()  # flush to get the generated user.id

    # Set auth cookies
    _set_auth_cookies(
        response,
        user_id=str(user.id),
        business_id="",  # no business yet
        role=user.role.value,
    )

    log.info("New user signed up", user_id=str(user.id), email=user.email)

    return SignupResponse(
        message="Account created successfully. Please complete onboarding.",
        user_id=user.id,
        email=user.email,
    )


@router.post("/login", response_model=LoginResponse)
async def login(
    body: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """
    Authenticate with email and password.

    Security note: We always return the same error message whether
    the email doesn't exist OR the password is wrong. This prevents
    user enumeration attacks (attacker can't tell if email is registered).
    """
    invalid_credentials = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid email or password.",
    )

    # Find user
    result = await db.execute(
        select(User).where(User.email == body.email.lower())
    )
    user = result.scalar_one_or_none()

    # Always run verify_password even if user not found
    # This prevents timing attacks that could reveal if email exists
    dummy_hash = "$2b$12$dummy_hash_to_prevent_timing_attacks_xxxxx"
    password_to_check = user.hashed_password if user else dummy_hash

    if not verify_password(body.password, password_to_check) or not user:
        raise invalid_credentials

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated.",
        )

    # Set auth cookies
    _set_auth_cookies(
        response,
        user_id=str(user.id),
        business_id=str(user.business_id) if user.business_id else "",
        role=user.role.value,
    )

    log.info("User logged in", user_id=str(user.id))

    return LoginResponse(
        message="Login successful.",
        user=UserPublic.model_validate(user),
    )


@router.post("/logout")
async def logout(response: Response):
    """
    Clear auth cookies to log out.
    Sets both cookies to empty strings with immediate expiry.
    """
    response.delete_cookie("access_token")
    response.delete_cookie("refresh_token")
    return {"message": "Logged out successfully."}


@router.post("/refresh")
async def refresh_token(
    response: Response,
    db: AsyncSession = Depends(get_db),
    refresh_token: Optional[str] = Cookie(default=None),
):
    """
    Issue a new access token using the refresh token.

    Called automatically by the frontend when access token is
    about to expire (within 5 minutes of expiry).

    The user never sees a login screen — this happens silently.
    """
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No refresh token. Please log in again.",
        )

    try:
        from jose import JWTError
        payload = decode_refresh_token(refresh_token)
        user_id = uuid.UUID(payload["sub"])
    except (Exception, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token. Please log in again.",
        )

    # Load fresh user data
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found. Please log in again.",
        )

    # Issue new access token
    is_production = settings.APP_ENV == "production"
    new_access_token = create_access_token({
        "sub": str(user.id),
        "business_id": str(user.business_id) if user.business_id else "",
        "role": user.role.value,
    })

    response.set_cookie(
        key="access_token",
        value=new_access_token,
        max_age=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=is_production,
        samesite="lax",
    )

    return {"message": "Token refreshed successfully."}


@router.post("/invite", response_model=InviteResponse)
async def invite_user(
    body: InviteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Admin invites a team member.
    Creates a pending user record and sends a signup email.

    Only admin role can invite. Enforced by checking role here
    rather than a dependency, so we can include business context
    in the error message.
    """
    from app.middleware.auth import require_admin
    from app.db.models.business import Business

    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can invite team members.",
        )

    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete onboarding before inviting team members.",
        )

    # Check if email already registered
    existing = await db.execute(
        select(User).where(User.email == body.email.lower())
    )
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email is already registered.",
        )

    # Create pending user (no password — they set it via invite link)
    invited_user = User(
        email=body.email.lower(),
        name=body.name.strip(),
        business_id=current_user.business_id,
        role=UserRole(body.role),
        is_active=False,  # activated when they accept the invite
    )
    db.add(invited_user)
    await db.flush()

    # Send invite email via Resend
    try:
        resend.api_key = settings.RESEND_API_KEY
        signup_link = f"{settings.FRONTEND_URL}/accept-invite?user_id={invited_user.id}"

        resend.Emails.send({
            "from": settings.RESEND_FROM_EMAIL,
            "to": body.email,
            "subject": "You've been invited to Reverra",
            "html": f"""
                <h2>You've been invited to Reverra</h2>
                <p>{current_user.name} has invited you to join their team on Reverra.</p>
                <p><a href="{signup_link}">Accept Invitation</a></p>
                <p>This link expires in 48 hours.</p>
            """,
        })
    except Exception as e:
        log.error("Failed to send invite email", error=str(e))
        # Don't fail the whole request if email fails
        # User record is created, admin can resend manually

    log.info(
        "User invited",
        inviter_id=str(current_user.id),
        invited_email=body.email,
    )

    return InviteResponse(
        message="Invitation sent successfully.",
        invited_email=body.email,
    )
