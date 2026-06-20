"""
app/core/security.py
─────────────────────
JWT token creation and verification.
Password hashing using bcrypt.

How JWT works in Reverra:
1. User logs in → we verify credentials → create a JWT token
2. JWT contains: user_id, business_id, role, expiry time
3. We sign the JWT with JWT_SECRET_KEY (only we have this key)
4. Client stores JWT in httpOnly cookie (browser auto-sends it)
5. Every request → we verify the JWT signature → extract user info
6. If signature is wrong or token expired → 401 Unauthorized

Why httpOnly cookie and not localStorage?
- localStorage is accessible by JavaScript → XSS attack steals it
- httpOnly cookie is NOT accessible by JavaScript → XSS-safe
- Browser sends it automatically on every request to our domain
"""

from datetime import datetime, timedelta, timezone
from typing import Any
from jose import jwt, JWTError
from passlib.context import CryptContext
from app.core.config import settings


# ── Password hashing ───────────────────────────────────────────
# bcrypt is the industry standard for password hashing
# It's slow by design — makes brute force attacks impractical
# schemes=["bcrypt"]: use bcrypt algorithm
# deprecated="auto": if user has old hash format, auto-upgrade on login
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """Hash a plain text password. Call on signup."""
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a plain text password against a hash.
    Call on login. Returns True if match, False otherwise.
    Never compare passwords directly — always use this function.
    """
    return pwd_context.verify(plain_password, hashed_password)


# ── JWT tokens ─────────────────────────────────────────────────

def create_access_token(data: dict[str, Any]) -> str:
    """
    Create a short-lived JWT access token (60 minutes).

    data must contain:
        - sub: user_id (string)
        - business_id: UUID (string)
        - role: "admin" or "user"

    The token is signed with JWT_SECRET_KEY.
    Anyone who has this key can verify the token.
    Keep this key secret — rotate it if compromised.
    """
    payload = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES
    )
    payload.update({
        "exp": expire,
        "type": "access",
        "iat": datetime.now(timezone.utc),  # issued at
    })
    return jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )


def create_refresh_token(data: dict[str, Any]) -> str:
    """
    Create a long-lived JWT refresh token (30 days).

    Used to get a new access token without asking user to log in again.
    Only contains user_id — minimal data for security.
    Store in a separate httpOnly cookie.
    """
    payload = {"sub": data["sub"]}
    expire = datetime.now(timezone.utc) + timedelta(
        days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS
    )
    payload.update({
        "exp": expire,
        "type": "refresh",
        "iat": datetime.now(timezone.utc),
    })
    return jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )


def decode_token(token: str) -> dict[str, Any]:
    """
    Decode and verify a JWT token.

    Raises:
        JWTError: if token is invalid, expired, or tampered with
        ValueError: if token type doesn't match expected

    Returns the full payload dict on success.
    """
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        return payload
    except JWTError as e:
        raise JWTError(f"Invalid token: {e}")


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode specifically an access token. Validates type field."""
    payload = decode_token(token)
    if payload.get("type") != "access":
        raise JWTError("Not an access token")
    return payload


def decode_refresh_token(token: str) -> dict[str, Any]:
    """Decode specifically a refresh token. Validates type field."""
    payload = decode_token(token)
    if payload.get("type") != "refresh":
        raise JWTError("Not a refresh token")
    return payload
