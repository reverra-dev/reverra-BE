"""
app/schemas/business.py
────────────────────────
Pydantic schemas for business, reviews, reports, and triggers.
"""

from pydantic import BaseModel, field_validator
from typing import Optional
import uuid
from datetime import datetime


# ── Business onboarding ────────────────────────────────────────

class OnboardRequest(BaseModel):
    name: str
    type: str
    tone: str
    city: str
    country: str = "UAE"
    timezone: str = "Asia/Dubai"

    @field_validator("type")
    @classmethod
    def valid_type(cls, v: str) -> str:
        valid = ["restaurant","cafe","hotel","clinic","salon","gym","retail","other"]
        if v not in valid:
            raise ValueError(f"Type must be one of: {', '.join(valid)}")
        return v

    @field_validator("tone")
    @classmethod
    def valid_tone(cls, v: str) -> str:
        if v not in ["friendly", "professional", "warm"]:
            raise ValueError("Tone must be: friendly, professional, or warm")
        return v


class OnboardResponse(BaseModel):
    message: str
    business_id: uuid.UUID


# ── Business settings ──────────────────────────────────────────

class NotificationPreferences(BaseModel):
    email_report: bool = True
    sms_alert: bool = True
    sms_stars: list[int] = [1, 2]

    @field_validator("sms_stars")
    @classmethod
    def valid_stars(cls, v: list[int]) -> list[int]:
        if not all(1 <= s <= 5 for s in v):
            raise ValueError("Star ratings must be between 1 and 5")
        return v


class SettingsResponse(BaseModel):
    id: uuid.UUID
    name: str
    type: str
    tone: str
    city: str
    country: str
    timezone: str
    gbp_connected: bool
    gbp_connected_at: Optional[datetime]
    notification_preferences: dict
    subscription_plan: Optional[str]
    subscription_status: Optional[str]

    model_config = {"from_attributes": True}


class SettingsUpdateRequest(BaseModel):
    name: Optional[str] = None
    tone: Optional[str] = None
    timezone: Optional[str] = None
    notification_preferences: Optional[NotificationPreferences] = None

    @field_validator("tone")
    @classmethod
    def valid_tone(cls, v: Optional[str]) -> Optional[str]:
        if v and v not in ["friendly", "professional", "warm"]:
            raise ValueError("Tone must be: friendly, professional, or warm")
        return v


# ── GBP ───────────────────────────────────────────────────────

class GBPStatusResponse(BaseModel):
    connected: bool
    gbp_account_id: Optional[str]
    connected_at: Optional[datetime]


class GBPConnectResponse(BaseModel):
    auth_url: str
    message: str


# ── Reviews ───────────────────────────────────────────────────

class FakeSignalsSchema(BaseModel):
    """Individual scores (0-100) for each of the 8 fake review signals."""
    location_distance: Optional[float] = None    # reviewer far from business
    account_age_days: Optional[float] = None     # reviewer account very new
    total_review_count: Optional[float] = None   # reviewer has very few reviews
    same_day_burst: Optional[float] = None       # many reviews posted same day
    review_length: Optional[float] = None        # 1-star with no text
    crm_match: Optional[float] = None            # no matching CRM record
    timing_pattern: Optional[float] = None       # suspicious posting time
    copy_paste: Optional[float] = None           # same text on other listings


class ReviewResponse(BaseModel):
    id: uuid.UUID
    google_review_id: str
    reviewer_name: Optional[str]
    reviewer_location: Optional[str]
    reviewer_total_reviews: Optional[int]
    star_rating: int
    review_text: Optional[str]
    review_date: datetime
    fake_score: Optional[float]
    fake_signals: Optional[dict]
    fake_reason: Optional[str]
    is_fake_flagged: bool
    reply_status: str
    reply_text: Optional[str]
    reply_posted_at: Optional[datetime]
    created_at: datetime

    model_config = {"from_attributes": True}


class ReviewListResponse(BaseModel):
    reviews: list[ReviewResponse]
    total: int
    page: int
    limit: int
    total_pages: int


# ── Reports ───────────────────────────────────────────────────

class DailyReportResponse(BaseModel):
    id: uuid.UUID
    report_date: datetime
    total_reviews: int
    positive_count: int
    neutral_count: int
    negative_count: int
    replies_sent: int
    reply_success_rate: float
    fake_flagged_count: int
    avg_rating: Optional[float]
    avg_rating_delta: Optional[float]
    email_sent: bool

    model_config = {"from_attributes": True}


class DashboardSummaryResponse(BaseModel):
    total_reviews_this_month: int
    replied_this_month: int
    reply_rate: float
    avg_star_rating: Optional[float]
    fake_flagged_this_month: int
    reviews_trend: str       # "up", "down", "stable"
    rating_trend: str        # "up", "down", "stable"


# ── Triggers ─────────────────────────────────────────────────

class TriggerResponse(BaseModel):
    message: str
    queued: bool


# ── Stripe ───────────────────────────────────────────────────

class CheckoutRequest(BaseModel):
    plan: str

    @field_validator("plan")
    @classmethod
    def valid_plan(cls, v: str) -> str:
        if v not in ["starter", "pro", "agency"]:
            raise ValueError("Plan must be: starter, pro, or agency")
        return v


class CheckoutResponse(BaseModel):
    checkout_url: str
    message: str
