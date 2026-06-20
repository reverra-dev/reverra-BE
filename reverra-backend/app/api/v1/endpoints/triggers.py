"""
app/api/v1/endpoints/triggers.py
──────────────────────────────────
Manual trigger endpoints — business owner can request
immediate actions rather than waiting for scheduled jobs.

Rate limited using Redis to prevent abuse.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
import structlog

from app.db.base import get_db
from app.db.models.business import User
from app.middleware.auth import require_admin, require_active_subscription
from app.services.servicebus import publish_fetch_reviews, publish_generate_report
from app.services.cache import check_rate_limit
from app.schemas.business import TriggerResponse
from app.core.config import settings

router = APIRouter(prefix="/triggers", tags=["Manual Triggers"])
log = structlog.get_logger()


@router.post("/fetch-reviews", response_model=TriggerResponse)
async def trigger_fetch_reviews(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Manually trigger a review fetch for this business.
    Publishes a message to Service Bus — Review Fetcher picks it up.

    Rate limited: once per 10 minutes per business.
    This prevents business owners from hammering the GBP API.
    """
    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete onboarding first.",
        )

    # Check rate limit
    rate_key = f"rate_limit:fetch_reviews:{current_user.business_id}"
    allowed, retry_after = await check_rate_limit(
        rate_key,
        settings.RATE_LIMIT_FETCH_REVIEWS_SECONDS,
    )

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {retry_after} seconds before fetching reviews again.",
            headers={"Retry-After": str(retry_after)},
        )

    # Publish to Service Bus
    await publish_fetch_reviews(current_user.business_id)

    log.info(
        "Manual review fetch triggered",
        business_id=str(current_user.business_id),
        user_id=str(current_user.id),
    )

    return TriggerResponse(
        message="Review fetch queued. New reviews will appear in 1-2 minutes.",
        queued=True,
    )


@router.post("/generate-report", response_model=TriggerResponse)
async def trigger_generate_report(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Manually trigger a report generation and email send.

    Rate limited: once per hour per business.
    """
    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete onboarding first.",
        )

    rate_key = f"rate_limit:generate_report:{current_user.business_id}"
    allowed, retry_after = await check_rate_limit(
        rate_key,
        settings.RATE_LIMIT_GENERATE_REPORT_SECONDS,
    )

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {retry_after // 60} minutes before generating another report.",
            headers={"Retry-After": str(retry_after)},
        )

    await publish_generate_report(current_user.business_id)

    log.info(
        "Manual report generation triggered",
        business_id=str(current_user.business_id),
    )

    return TriggerResponse(
        message="Report generation queued. You'll receive an email within 2-3 minutes.",
        queued=True,
    )
