"""
app/middleware/auth.py
──────────────────────
FastAPI dependency functions for authentication and authorization.

These are used in every protected endpoint as:
    current_user: User = Depends(get_current_user)
    current_user: User = Depends(require_admin)

How FastAPI dependencies work:
- Depends() runs the function before the endpoint handler
- If the dependency raises HTTPException, the endpoint never runs
- Dependencies can depend on other dependencies (chaining)

The chain for a protected admin endpoint:
    Request
    → get_token_from_cookie()   reads JWT from httpOnly cookie
    → get_current_user()        verifies JWT, loads user from DB
    → require_admin()           checks role == admin
    → endpoint handler runs
"""

from fastapi import Depends, HTTPException, Cookie, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from jose import JWTError
from typing import Optional
import uuid

from app.db.base import get_db
from app.db.models.business import User, UserRole, Subscription, SubscriptionStatus
from app.core.security import decode_access_token


# ── Token extraction ───────────────────────────────────────────

async def get_token_from_cookie(
    access_token: Optional[str] = Cookie(default=None)
) -> str:
    """
    Extracts JWT from the httpOnly cookie named 'access_token'.
    The cookie is set by the login endpoint.
    Raises 401 if no cookie present.
    """
    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated. Please log in.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return access_token


# ── Core auth dependency ───────────────────────────────────────

async def get_current_user(
    token: str = Depends(get_token_from_cookie),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Verifies the JWT token and returns the current User object.

    Steps:
    1. Decode JWT — checks signature and expiry
    2. Extract user_id from payload
    3. Load User from PostgreSQL
    4. Check user is active (not soft-deleted)

    This dependency is the foundation — all other auth
    dependencies (require_admin, require_subscription) depend on this.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials. Please log in again.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = decode_access_token(token)
        user_id_str: str = payload.get("sub")
        if not user_id_str:
            raise credentials_exception
        user_id = uuid.UUID(user_id_str)
    except (JWTError, ValueError):
        raise credentials_exception

    # Load user from DB
    result = await db.execute(
        select(User).where(User.id == user_id)
    )
    user = result.scalar_one_or_none()

    if user is None:
        raise credentials_exception

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated.",
        )

    return user


# ── Role-based dependencies ────────────────────────────────────

async def require_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """
    Requires the current user to have admin role.
    Use on: settings PATCH, GBP connect/disconnect, user invites,
            manual triggers, billing endpoints.

    Returns the user if admin, raises 403 if not.
    """
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required for this action.",
        )
    return current_user


async def require_active_subscription(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Requires an active subscription OR a valid trial.
    Use on: any feature endpoint that costs money to run
            (review listing, reports, etc.)

    Trial is valid until trial_replies_limit is exhausted.
    After that, user must upgrade to continue.
    """
    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Please complete onboarding first.",
        )

    result = await db.execute(
        select(Subscription).where(
            Subscription.business_id == current_user.business_id
        )
    )
    subscription = result.scalar_one_or_none()

    if subscription is None:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="No subscription found. Please complete onboarding.",
        )

    # Active paid subscription — always allowed
    if subscription.status == SubscriptionStatus.ACTIVE:
        return current_user

    # Trial — allowed only if replies remaining
    if subscription.status == SubscriptionStatus.TRIAL:
        if subscription.trial_replies_used < subscription.trial_replies_limit:
            return current_user
        else:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=(
                    f"Your free trial of {subscription.trial_replies_limit} "
                    "replies has been used. Please upgrade to continue."
                ),
            )

    # Inactive or cancelled
    raise HTTPException(
        status_code=status.HTTP_402_PAYMENT_REQUIRED,
        detail="Your subscription is inactive. Please upgrade to continue.",
    )


async def require_gbp_connected(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Requires the business to have a connected GBP account.
    Use on: any endpoint that implies GBP data exists.
    """
    from app.db.models.business import Business

    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please complete onboarding first.",
        )

    result = await db.execute(
        select(Business).where(Business.id == current_user.business_id)
    )
    business = result.scalar_one_or_none()

    if not business or not business.gbp_connected:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please connect your Google Business Profile first.",
        )

    return current_user
