"""
app/schemas/auth.py
────────────────────
Pydantic schemas for auth endpoints.

Schemas serve two purposes:
1. Request validation — FastAPI validates incoming JSON against
   the schema before the endpoint code even runs. Wrong type,
   missing field, invalid email → automatic 422 response.

2. Response serialization — shapes what JSON gets sent back.
   Ensures we never accidentally return hashed passwords or
   internal fields to the client.

Naming convention:
  - *Request: what the client sends (input)
  - *Response: what we send back (output)
  - *Base: shared fields between request and response
"""

from pydantic import BaseModel, EmailStr, field_validator
import uuid
from datetime import datetime


# ── Signup ─────────────────────────────────────────────────────

class SignupRequest(BaseModel):
    email: EmailStr          # Pydantic validates email format automatically
    password: str
    name: str

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        """
        Enforce minimum password requirements.
        We check this here so the error message is clear and consistent.
        """
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        if not any(c.isupper() for c in v):
            raise ValueError("Password must contain at least one uppercase letter")
        if not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one number")
        return v

    @field_validator("name")
    @classmethod
    def name_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Name cannot be empty")
        return v.strip()


class SignupResponse(BaseModel):
    message: str
    user_id: uuid.UUID
    email: str


# ── Login ──────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class LoginResponse(BaseModel):
    message: str
    user: "UserPublic"
    # Note: JWT token is set in httpOnly cookie, NOT returned in body
    # This is intentional — httpOnly cookies can't be stolen by JS


# ── User public schema ─────────────────────────────────────────
# This is safe to return to the client — no sensitive fields

class UserPublic(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: str
    business_id: uuid.UUID | None
    created_at: datetime

    # Pydantic v2: allows reading from SQLAlchemy ORM objects
    model_config = {"from_attributes": True}


# ── Token refresh ──────────────────────────────────────────────

class RefreshResponse(BaseModel):
    message: str
    # New access token set in cookie — nothing returned in body


# ── Invite ────────────────────────────────────────────────────

class InviteRequest(BaseModel):
    email: EmailStr
    role: str
    name: str

    @field_validator("role")
    @classmethod
    def valid_role(cls, v: str) -> str:
        if v not in ["admin", "user"]:
            raise ValueError("Role must be 'admin' or 'user'")
        return v


class InviteResponse(BaseModel):
    message: str
    invited_email: str


# Update forward reference
LoginResponse.model_rebuild()
