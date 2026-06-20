"""
app/db/models/business.py
──────────────────────────
SQLAlchemy models for Business, User, and Subscription.

These are the core identity tables. Everything else (reviews,
reports, CRM records) has a foreign key pointing to businesses.

Design decisions:
- UUIDs as primary keys (not integers) — safe to expose in URLs,
  no sequential enumeration attacks
- created_at/updated_at on every table — always needed for debugging
- Soft deletes via is_active flag — never hard delete business data
"""

import uuid
from datetime import datetime
from sqlalchemy import (
    String, Boolean, DateTime, Text, ForeignKey,
    Enum as SAEnum, func, UUID
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB
import enum
from app.db.base import Base


# ── Enums ──────────────────────────────────────────────────────

class UserRole(str, enum.Enum):
    ADMIN = "admin"   # full access: all locations, billing, user management
    USER = "user"     # restricted: assigned location only, no billing


class BusinessTone(str, enum.Enum):
    FRIENDLY = "friendly"
    PROFESSIONAL = "professional"
    WARM = "warm"


class BusinessType(str, enum.Enum):
    RESTAURANT = "restaurant"
    CAFE = "cafe"
    HOTEL = "hotel"
    CLINIC = "clinic"
    SALON = "salon"
    GYM = "gym"
    RETAIL = "retail"
    OTHER = "other"


class SubscriptionStatus(str, enum.Enum):
    TRIAL = "trial"
    ACTIVE = "active"
    INACTIVE = "inactive"
    CANCELLED = "cancelled"


class SubscriptionPlan(str, enum.Enum):
    TRIAL = "trial"
    STARTER = "starter"    # AED 130/month
    PRO = "pro"            # AED 250/month
    AGENCY = "agency"      # AED 350/month


# ── Business model ─────────────────────────────────────────────

class Business(Base):
    __tablename__ = "businesses"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[BusinessType] = mapped_column(
        SAEnum(BusinessType), nullable=False
    )
    tone: Mapped[BusinessTone] = mapped_column(
        SAEnum(BusinessTone), nullable=False, default=BusinessTone.FRIENDLY
    )

    # Location info — used for fake review distance scoring
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    country: Mapped[str] = mapped_column(String(100), nullable=False, default="UAE")
    timezone: Mapped[str] = mapped_column(String(50), nullable=False, default="Asia/Dubai")
    latitude: Mapped[float | None] = mapped_column(nullable=True)
    longitude: Mapped[float | None] = mapped_column(nullable=True)

    # GBP connection — set after OAuth flow completes
    # gbp_account_id: the Google Business Profile account ID
    # GBP tokens are stored in Key Vault, NOT in the DB
    # Key Vault keys: gbp-access-{business_id} and gbp-refresh-{business_id}
    gbp_account_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    gbp_location_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    gbp_connected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Notification preferences — stored as JSONB for flexibility
    # Example: {"email_report": true, "sms_alert": true, "sms_stars": [1, 2]}
    notification_preferences: Mapped[dict] = mapped_column(
        JSONB, nullable=False,
        default=lambda: {
            "email_report": True,
            "sms_alert": True,
            "sms_stars": [1, 2],  # which star ratings trigger SMS
        }
    )

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    # ── Relationships ─────────────────────────────────────────
    users: Mapped[list["User"]] = relationship(
        "User", back_populates="business", cascade="all, delete-orphan"
    )
    subscription: Mapped["Subscription"] = relationship(
        "Subscription", back_populates="business", uselist=False
    )

    def __repr__(self) -> str:
        return f"<Business {self.name} ({self.id})>"

    @property
    def gbp_connected(self) -> bool:
        return self.gbp_account_id is not None


# ── User model ─────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # business_id: null until user completes onboarding
    business_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=True,
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    # hashed_password: we store the bcrypt hash, never plain text
    # When using Azure Entra ID, this can be null (Entra manages passwords)
    # We keep it for flexibility — some teams prefer local auth in dev
    hashed_password: Mapped[str | None] = mapped_column(String(255), nullable=True)

    role: Mapped[UserRole] = mapped_column(
        SAEnum(UserRole), nullable=False, default=UserRole.ADMIN
    )

    # phone: optional, used for SMS alerts
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # entra_id: the user's ID in Azure Entra ID
    # Used to link Entra users to our database users
    entra_id: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    # ── Relationships ─────────────────────────────────────────
    business: Mapped["Business"] = relationship(
        "Business", back_populates="users"
    )

    def __repr__(self) -> str:
        return f"<User {self.email} ({self.role})>"


# ── Subscription model ─────────────────────────────────────────

class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("businesses.id", ondelete="CASCADE"),
        unique=True,  # one subscription per business
        nullable=False,
    )

    status: Mapped[SubscriptionStatus] = mapped_column(
        SAEnum(SubscriptionStatus),
        nullable=False,
        default=SubscriptionStatus.TRIAL,
    )
    plan: Mapped[SubscriptionPlan] = mapped_column(
        SAEnum(SubscriptionPlan),
        nullable=False,
        default=SubscriptionPlan.TRIAL,
    )

    # Trial tracking
    trial_replies_used: Mapped[int] = mapped_column(default=0)
    trial_replies_limit: Mapped[int] = mapped_column(default=10)

    # Stripe IDs — set after first payment
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_price_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Billing period
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    # ── Relationships ─────────────────────────────────────────
    business: Mapped["Business"] = relationship(
        "Business", back_populates="subscription"
    )

    @property
    def is_active(self) -> bool:
        return self.status == SubscriptionStatus.ACTIVE

    @property
    def on_trial(self) -> bool:
        return self.status == SubscriptionStatus.TRIAL

    @property
    def trial_exhausted(self) -> bool:
        return self.on_trial and self.trial_replies_used >= self.trial_replies_limit
