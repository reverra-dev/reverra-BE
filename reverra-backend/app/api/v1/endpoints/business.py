"""
app/api/v1/endpoints/business.py
──────────────────────────────────
Business onboarding, settings, reviews, reports, and dashboard summary.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, update
from sqlalchemy.orm import selectinload
from typing import Optional
import uuid
import math
from datetime import datetime, timezone, timedelta
import structlog

from app.db.base import get_db
from app.db.models.business import (
    User, Business, Subscription,
    SubscriptionStatus, SubscriptionPlan,
    BusinessType, BusinessTone,
)
from app.db.models.review import Review, DailyReport, ReplyStatus
from app.middleware.auth import (
    get_current_user, require_admin,
    require_active_subscription,
)
from app.services.cache import (
    cache_get, cache_set, cache_delete,
    reviews_cache_key, invalidate_reviews_cache,
)
from app.schemas.business import (
    OnboardRequest, OnboardResponse,
    SettingsResponse, SettingsUpdateRequest,
    ReviewListResponse, ReviewResponse,
    DailyReportResponse, DashboardSummaryResponse,
)
from app.core.config import settings

router = APIRouter(prefix="/business", tags=["Business"])
log = structlog.get_logger()


# ── Onboarding ─────────────────────────────────────────────────

@router.post("/onboard", response_model=OnboardResponse, status_code=201)
async def onboard_business(
    body: OnboardRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    First-time business setup after signup.

    Creates business record and subscription (trial) in a single
    database transaction. If subscription creation fails, the
    business record is also rolled back — no orphaned records.
    """
    if current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already have a business set up. Go to settings to make changes.",
        )

    # Create business and subscription in one transaction
    # The get_db() dependency handles commit/rollback automatically
    business = Business(
        name=body.name.strip(),
        type=BusinessType(body.type),
        tone=BusinessTone(body.tone),
        city=body.city.strip(),
        country=body.country,
        timezone=body.timezone,
    )
    db.add(business)
    await db.flush()  # flush to get business.id before creating subscription

    # Create trial subscription
    subscription = Subscription(
        business_id=business.id,
        status=SubscriptionStatus.TRIAL,
        plan=SubscriptionPlan.TRIAL,
    )
    db.add(subscription)

    # Associate user with business and set role to admin
    await db.execute(
        update(User)
        .where(User.id == current_user.id)
        .values(business_id=business.id, role="admin")
    )

    log.info(
        "Business onboarded",
        business_id=str(business.id),
        user_id=str(current_user.id),
    )

    return OnboardResponse(
        message="Business set up successfully. Now connect your Google Business Profile.",
        business_id=business.id,
    )


# ── Settings ───────────────────────────────────────────────────

@router.get("/settings", response_model=SettingsResponse)
async def get_settings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Get business settings for the dashboard.
    Cached in Redis for 10 minutes.
    """
    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete onboarding first.",
        )

    cache_key = f"settings:{current_user.business_id}"
    cached = await cache_get(cache_key)
    if cached:
        return SettingsResponse(**cached)

    # Load business with subscription (single query using join)
    result = await db.execute(
        select(Business)
        .options(selectinload(Business.subscription))
        .where(Business.id == current_user.business_id)
    )
    business = result.scalar_one_or_none()

    if not business:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business not found.",
        )

    response_data = SettingsResponse(
        id=business.id,
        name=business.name,
        type=business.type.value,
        tone=business.tone.value,
        city=business.city,
        country=business.country,
        timezone=business.timezone,
        gbp_connected=business.gbp_connected,
        gbp_connected_at=business.gbp_connected_at,
        notification_preferences=business.notification_preferences,
        subscription_plan=business.subscription.plan.value if business.subscription else None,
        subscription_status=business.subscription.status.value if business.subscription else None,
    )

    await cache_set(cache_key, response_data.model_dump(), settings.CACHE_TTL_SETTINGS)

    return response_data


@router.patch("/settings")
async def update_settings(
    body: SettingsUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Update business settings. Admin only.
    Only updates fields that are provided (partial update).
    Invalidates Redis cache after update.
    """
    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete onboarding first.",
        )

    # Build update dict from non-None fields only
    update_data = {}
    if body.name is not None:
        update_data["name"] = body.name.strip()
    if body.tone is not None:
        update_data["tone"] = BusinessTone(body.tone)
    if body.timezone is not None:
        update_data["timezone"] = body.timezone
    if body.notification_preferences is not None:
        update_data["notification_preferences"] = body.notification_preferences.model_dump()

    if not update_data:
        return {"message": "No changes provided."}

    await db.execute(
        update(Business)
        .where(Business.id == current_user.business_id)
        .values(**update_data)
    )

    # Invalidate settings cache
    await cache_delete(f"settings:{current_user.business_id}")

    log.info("Business settings updated", business_id=str(current_user.business_id))

    return {"message": "Settings updated successfully."}


# ── Reviews ────────────────────────────────────────────────────

@router.get("/reviews", response_model=ReviewListResponse)
async def list_reviews(
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    reply_status: Optional[str] = Query(default="all"),
    stars: Optional[str] = Query(default="all"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_active_subscription),
):
    """
    Paginated review list for the dashboard.

    Query params:
    - page: page number (default 1)
    - limit: reviews per page (default 20, max 100)
    - reply_status: pending | replied | failed | all
    - stars: 1|2|3|4|5|all

    Results are cached in Redis for 5 minutes.
    Cache is invalidated when AI Service posts a new reply.
    """
    if not current_user.business_id:
        raise HTTPException(status_code=400, detail="Complete onboarding first.")

    # Check cache first
    cache_key = reviews_cache_key(
        current_user.business_id, page, limit, reply_status or "all", stars or "all"
    )
    cached = await cache_get(cache_key)
    if cached:
        return ReviewListResponse(**cached)

    # Build query with filters
    query = select(Review).where(Review.business_id == current_user.business_id)

    if reply_status and reply_status != "all":
        try:
            query = query.where(Review.reply_status == ReplyStatus(reply_status))
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {reply_status}")

    if stars and stars != "all":
        try:
            star_int = int(stars)
            query = query.where(Review.star_rating == star_int)
        except ValueError:
            raise HTTPException(status_code=400, detail="Stars must be 1-5 or 'all'")

    # Count total matching reviews (for pagination)
    count_result = await db.execute(
        select(func.count()).select_from(query.subquery())
    )
    total = count_result.scalar()

    # Fetch paginated results, newest first
    offset = (page - 1) * limit
    result = await db.execute(
        query.order_by(Review.review_date.desc()).offset(offset).limit(limit)
    )
    reviews = result.scalars().all()

    response_data = ReviewListResponse(
        reviews=[ReviewResponse.model_validate(r) for r in reviews],
        total=total,
        page=page,
        limit=limit,
        total_pages=math.ceil(total / limit) if total > 0 else 0,
    )

    # Cache for 5 minutes
    await cache_set(cache_key, response_data.model_dump(), settings.CACHE_TTL_REVIEWS)

    return response_data


@router.get("/reviews/{review_id}", response_model=ReviewResponse)
async def get_review(
    review_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_active_subscription),
):
    """
    Get a single review with full fake score breakdown.
    """
    result = await db.execute(
        select(Review).where(
            Review.id == review_id,
            Review.business_id == current_user.business_id,
        )
    )
    review = result.scalar_one_or_none()

    if not review:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Review not found.",
        )

    return ReviewResponse.model_validate(review)


# ── Reports ────────────────────────────────────────────────────

@router.get("/reports/daily", response_model=list[DailyReportResponse])
async def list_daily_reports(
    from_date: Optional[datetime] = Query(default=None),
    to_date: Optional[datetime] = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_active_subscription),
):
    """
    List daily reports, optionally filtered by date range.
    Default: last 30 days.
    """
    if not current_user.business_id:
        raise HTTPException(status_code=400, detail="Complete onboarding first.")

    query = select(DailyReport).where(
        DailyReport.business_id == current_user.business_id
    )

    if from_date:
        query = query.where(DailyReport.report_date >= from_date)
    if to_date:
        query = query.where(DailyReport.report_date <= to_date)
    else:
        # Default to last 30 days
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        query = query.where(DailyReport.report_date >= cutoff)

    result = await db.execute(query.order_by(DailyReport.report_date.desc()))
    reports = result.scalars().all()

    return [DailyReportResponse.model_validate(r) for r in reports]


@router.get("/dashboard/summary", response_model=DashboardSummaryResponse)
async def get_dashboard_summary(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_active_subscription),
):
    """
    Dashboard homepage summary widget.
    Heavily cached — most accessed endpoint in the app.
    Cache is invalidated when new replies are posted.
    """
    if not current_user.business_id:
        raise HTTPException(status_code=400, detail="Complete onboarding first.")

    cache_key = f"summary:{current_user.business_id}"
    cached = await cache_get(cache_key)
    if cached:
        return DashboardSummaryResponse(**cached)

    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    # Single query to get all stats for this month
    reviews_result = await db.execute(
        select(
            func.count(Review.id).label("total"),
            func.count(Review.id).filter(
                Review.reply_status == ReplyStatus.REPLIED
            ).label("replied"),
            func.avg(Review.star_rating).label("avg_rating"),
            func.count(Review.id).filter(
                Review.is_fake_flagged == True
            ).label("fake_flagged"),
        ).where(
            Review.business_id == current_user.business_id,
            Review.review_date >= month_start,
        )
    )
    stats = reviews_result.one()

    total = stats.total or 0
    replied = stats.replied or 0
    avg_rating = round(float(stats.avg_rating), 2) if stats.avg_rating else None
    fake_flagged = stats.fake_flagged or 0
    reply_rate = round((replied / total * 100), 1) if total > 0 else 0.0

    summary = DashboardSummaryResponse(
        total_reviews_this_month=total,
        replied_this_month=replied,
        reply_rate=reply_rate,
        avg_star_rating=avg_rating,
        fake_flagged_this_month=fake_flagged,
        reviews_trend="stable",  # calculated by Report Builder, simplified here
        rating_trend="stable",
    )

    await cache_set(cache_key, summary.model_dump(), settings.CACHE_TTL_SUMMARY)

    return summary
