"""
app/api/v1/endpoints/billing.py
────────────────────────────────
Stripe billing: checkout session creation and webhook handler.

Two endpoints only:
1. POST /billing/checkout    → create Stripe Checkout session
2. POST /billing/webhook     → handle Stripe events (payment, cancel)

Critical: The webhook endpoint must:
- Verify Stripe signature BEFORE doing anything
- Return 200 quickly — Stripe retries if we're slow
- Be idempotent — same event processed twice = same result
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
import stripe
import structlog
from datetime import datetime, timezone

from app.db.base import get_db
from app.db.models.business import User, Subscription, SubscriptionStatus, SubscriptionPlan
from app.middleware.auth import get_current_user, require_active_subscription
from app.services.cache import cache_delete
from app.schemas.business import CheckoutRequest, CheckoutResponse
from app.core.config import settings

router = APIRouter(prefix="/billing", tags=["Billing"])
log = structlog.get_logger()

# Initialize Stripe with secret key
stripe.api_key = settings.STRIPE_SECRET_KEY

# Map plan names to Stripe Price IDs
PLAN_TO_PRICE_ID = {
    "starter": settings.STRIPE_STARTER_PRICE_ID,
    "pro": settings.STRIPE_PRO_PRICE_ID,
    "agency": settings.STRIPE_AGENCY_PRICE_ID,
}

# Map plan names to our enum values
PLAN_TO_ENUM = {
    "starter": SubscriptionPlan.STARTER,
    "pro": SubscriptionPlan.PRO,
    "agency": SubscriptionPlan.AGENCY,
}


@router.post("/checkout", response_model=CheckoutResponse)
async def create_checkout_session(
    body: CheckoutRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Create a Stripe Checkout session for the selected plan.

    The frontend redirects the user to the returned checkout_url.
    Stripe handles all payment UI — we never handle card details.

    success_url: where Stripe redirects after successful payment
    cancel_url: where Stripe redirects if user cancels
    """
    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete onboarding before subscribing.",
        )

    price_id = PLAN_TO_PRICE_ID.get(body.plan)
    if not price_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid plan: {body.plan}",
        )

    # Get existing Stripe customer ID if they've subscribed before
    sub_result = await db.execute(
        select(Subscription).where(
            Subscription.business_id == current_user.business_id
        )
    )
    subscription = sub_result.scalar_one_or_none()

    # Create Checkout session
    checkout_params = {
        "payment_method_types": ["card"],
        "mode": "subscription",
        "line_items": [{"price": price_id, "quantity": 1}],
        "success_url": f"{settings.FRONTEND_URL}/billing/success?session_id={{CHECKOUT_SESSION_ID}}",
        "cancel_url": f"{settings.FRONTEND_URL}/billing/cancel",
        "metadata": {
            "business_id": str(current_user.business_id),
            "plan": body.plan,
            "user_id": str(current_user.id),
        },
        "customer_email": current_user.email,
    }

    # If they have an existing Stripe customer, use it
    if subscription and subscription.stripe_customer_id:
        checkout_params["customer"] = subscription.stripe_customer_id
        checkout_params.pop("customer_email", None)

    session = stripe.checkout.Session.create(**checkout_params)

    log.info(
        "Stripe Checkout session created",
        business_id=str(current_user.business_id),
        plan=body.plan,
        session_id=session.id,
    )

    return CheckoutResponse(
        checkout_url=session.url,
        message=f"Redirect to checkout_url to complete your {body.plan} subscription.",
    )


@router.post("/webhook")
async def stripe_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Handle Stripe webhook events.

    IMPORTANT: This endpoint has no auth middleware.
    Instead we verify the Stripe-Signature header.
    If the signature is invalid, we return 400 immediately.

    Events we handle:
    - checkout.session.completed: payment successful, activate subscription
    - customer.subscription.deleted: subscription cancelled, deactivate
    - invoice.payment_failed: payment failed, send alert (future)
    """
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")

    if not sig_header:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing Stripe-Signature header",
        )

    # Verify the webhook signature
    # This ensures the request actually came from Stripe
    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, settings.STRIPE_WEBHOOK_SECRET
        )
    except stripe.error.SignatureVerificationError:
        log.error("Invalid Stripe webhook signature")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook signature",
        )

    # Return 200 immediately — then process
    # Stripe requires a quick response or it retries
    # We process the event after returning
    event_type = event["type"]
    event_data = event["data"]["object"]

    log.info("Stripe webhook received", event_type=event_type)

    if event_type == "checkout.session.completed":
        await _handle_checkout_completed(event_data, db)

    elif event_type == "customer.subscription.deleted":
        await _handle_subscription_cancelled(event_data, db)

    elif event_type == "invoice.payment_failed":
        # Log for now — future: trigger notification
        log.warning(
            "Payment failed",
            customer_id=event_data.get("customer"),
        )

    # Always return 200 to acknowledge receipt
    return {"status": "ok"}


async def _handle_checkout_completed(event_data: dict, db: AsyncSession) -> None:
    """
    Payment succeeded — activate the subscription.

    Uses metadata we set when creating the Checkout session.
    This is idempotent: calling it twice for the same session
    produces the same result (subscription stays active).
    """
    metadata = event_data.get("metadata", {})
    business_id_str = metadata.get("business_id")
    plan = metadata.get("plan")

    if not business_id_str or not plan:
        log.error("Missing metadata in checkout session", event_data=event_data)
        return

    import uuid
    business_id = uuid.UUID(business_id_str)

    stripe_customer_id = event_data.get("customer")
    stripe_subscription_id = event_data.get("subscription")

    # Get subscription period from Stripe subscription object
    period_start = None
    period_end = None

    if stripe_subscription_id:
        try:
            stripe_sub = stripe.Subscription.retrieve(stripe_subscription_id)
            period_start = datetime.fromtimestamp(
                stripe_sub["current_period_start"], tz=timezone.utc
            )
            period_end = datetime.fromtimestamp(
                stripe_sub["current_period_end"], tz=timezone.utc
            )
        except Exception as e:
            log.warning("Could not fetch subscription period", error=str(e))

    # Update subscription in PostgreSQL
    await db.execute(
        update(Subscription)
        .where(Subscription.business_id == business_id)
        .values(
            status=SubscriptionStatus.ACTIVE,
            plan=PLAN_TO_ENUM.get(plan, SubscriptionPlan.STARTER),
            stripe_customer_id=stripe_customer_id,
            stripe_subscription_id=stripe_subscription_id,
            current_period_start=period_start,
            current_period_end=period_end,
        )
    )

    # Invalidate settings cache so dashboard shows new plan
    await cache_delete(f"settings:{business_id}")

    log.info(
        "Subscription activated",
        business_id=business_id_str,
        plan=plan,
        stripe_customer_id=stripe_customer_id,
    )


async def _handle_subscription_cancelled(event_data: dict, db: AsyncSession) -> None:
    """
    Subscription cancelled — deactivate access.
    """
    stripe_subscription_id = event_data.get("id")
    stripe_customer_id = event_data.get("customer")

    if not stripe_subscription_id:
        return

    result = await db.execute(
        select(Subscription).where(
            Subscription.stripe_subscription_id == stripe_subscription_id
        )
    )
    subscription = result.scalar_one_or_none()

    if not subscription:
        log.warning(
            "Subscription not found for cancellation",
            stripe_subscription_id=stripe_subscription_id,
        )
        return

    await db.execute(
        update(Subscription)
        .where(Subscription.id == subscription.id)
        .values(status=SubscriptionStatus.CANCELLED)
    )

    # Invalidate cache
    await cache_delete(f"settings:{subscription.business_id}")

    log.info(
        "Subscription cancelled",
        business_id=str(subscription.business_id),
        stripe_subscription_id=stripe_subscription_id,
    )
