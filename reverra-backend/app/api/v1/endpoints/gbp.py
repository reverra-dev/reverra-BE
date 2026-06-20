"""
app/api/v1/endpoints/gbp.py
────────────────────────────
Google Business Profile OAuth endpoints.

Flow:
1. GET /gbp/connect     → generate Google OAuth URL, redirect business owner
2. GET /gbp/callback    → Google redirects here with auth code
3. Exchange code for tokens
4. Store tokens in Key Vault
5. Update business record with GBP account ID

This is the most critical flow in the entire backend.
If this breaks, the whole product stops working.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
import secrets
import structlog
from datetime import datetime, timezone

from app.db.base import get_db
from app.db.models.business import User, Business
from app.middleware.auth import get_current_user, require_admin
from app.services.keyvault import store_gbp_tokens, delete_gbp_tokens
from app.services.cache import store_oauth_state, verify_and_consume_oauth_state
from app.schemas.business import GBPStatusResponse, GBPConnectResponse
from app.core.config import settings

router = APIRouter(prefix="/gbp", tags=["Google Business Profile"])
log = structlog.get_logger()


def _get_oauth_flow() -> Flow:
    """
    Create a Google OAuth2 flow object.

    The flow handles the entire OAuth dance:
    1. Building the authorization URL
    2. Exchanging the code for tokens

    client_config: we pass credentials inline instead of a file
    redirect_uri: must exactly match what's registered in Google Console
    scopes: the permissions we're requesting from the business owner
    """
    client_config = {
        "web": {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.GOOGLE_REDIRECT_URI],
        }
    }
    flow = Flow.from_client_config(
        client_config=client_config,
        scopes=settings.GOOGLE_SCOPES,
        redirect_uri=settings.GOOGLE_REDIRECT_URI,
    )
    return flow


@router.get("/connect", response_model=GBPConnectResponse)
async def connect_gbp(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Step 1 of GBP OAuth: Generate Google authorization URL.

    Returns the URL that the frontend should redirect the business
    owner to. When they click "Connect Google Business Profile",
    the frontend redirects to this URL.

    Security:
    - state: a random token stored in Redis (10 min TTL)
    - On callback, we verify state matches what we stored
    - This prevents CSRF attacks on the OAuth callback
    - access_type=offline: ensures we get a refresh token
    - prompt=consent: always show consent screen (gets refresh token)
    """
    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete onboarding before connecting Google Business Profile.",
        )

    flow = _get_oauth_flow()

    # Generate cryptographically random state token
    state = secrets.token_urlsafe(32)

    # Store state in Redis with user_id — verified on callback
    await store_oauth_state(state, current_user.id)

    # Generate the Google authorization URL
    auth_url, _ = flow.authorization_url(
        access_type="offline",    # get refresh token
        prompt="consent",         # always show consent (ensures refresh token)
        state=state,
        include_granted_scopes="true",
    )

    log.info("GBP OAuth initiated", user_id=str(current_user.id))

    return GBPConnectResponse(
        auth_url=auth_url,
        message="Redirect the business owner to auth_url to connect their Google Business Profile.",
    )


@router.get("/callback")
async def gbp_callback(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Step 2 of GBP OAuth: Handle Google's callback.

    Google redirects here after the business owner grants permission.
    URL contains: code (auth code), state (our CSRF token), scope.

    Steps:
    1. Validate state param (CSRF check)
    2. Exchange auth code for access + refresh tokens
    3. Get GBP account ID from Google API
    4. Store tokens in Key Vault
    5. Update business record
    6. Redirect to dashboard with success message
    """
    code = request.query_params.get("code")
    state = request.query_params.get("state")
    error = request.query_params.get("error")

    # Business owner denied permission
    if error:
        log.warning("GBP OAuth denied by user", error=error)
        return RedirectResponse(
            url=f"{settings.FRONTEND_URL}/settings?gbp_error=access_denied"
        )

    if not code or not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing code or state parameter from Google.",
        )

    # CSRF check — verify state matches what we stored in Redis
    # verify_and_consume_oauth_state deletes the state after reading
    # so it can only be used once (replay attack protection)
    user_id = await verify_and_consume_oauth_state(state)
    if not user_id:
        log.error("GBP OAuth state validation failed", state=state[:10])
        return RedirectResponse(
            url=f"{settings.FRONTEND_URL}/settings?gbp_error=invalid_state"
        )

    # Load the user and their business
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user or not user.business_id:
        return RedirectResponse(
            url=f"{settings.FRONTEND_URL}/settings?gbp_error=user_not_found"
        )

    try:
        # Exchange authorization code for OAuth tokens
        flow = _get_oauth_flow()
        flow.fetch_token(code=code)
        credentials = flow.credentials

        access_token = credentials.token
        refresh_token = credentials.refresh_token

        if not refresh_token:
            # This happens if the user already granted access before
            # and we didn't use prompt=consent
            # Should not happen with our flow, but handle gracefully
            log.error(
                "No refresh token received from Google",
                user_id=str(user_id),
            )
            return RedirectResponse(
                url=f"{settings.FRONTEND_URL}/settings?gbp_error=no_refresh_token"
            )

        # Get the GBP account ID using the access token
        gbp_account_id = await _get_gbp_account_id(access_token)

        if not gbp_account_id:
            return RedirectResponse(
                url=f"{settings.FRONTEND_URL}/settings?gbp_error=no_gbp_account"
            )

        # Get the first location ID for this account
        gbp_location_id = await _get_gbp_location_id(access_token, gbp_account_id)

        # Store tokens in Azure Key Vault
        # Key naming: gbp-access-{business_id} and gbp-refresh-{business_id}
        await store_gbp_tokens(
            business_id=user.business_id,
            access_token=access_token,
            refresh_token=refresh_token,
        )

        # Update business record with GBP IDs and connection timestamp
        await db.execute(
            update(Business)
            .where(Business.id == user.business_id)
            .values(
                gbp_account_id=gbp_account_id,
                gbp_location_id=gbp_location_id,
                gbp_connected_at=datetime.now(timezone.utc),
            )
        )

        log.info(
            "GBP connected successfully",
            user_id=str(user_id),
            business_id=str(user.business_id),
            gbp_account_id=gbp_account_id,
        )

        # Redirect to dashboard with success
        return RedirectResponse(
            url=f"{settings.FRONTEND_URL}/settings?gbp_success=true"
        )

    except Exception as e:
        log.error(
            "GBP OAuth token exchange failed",
            user_id=str(user_id),
            error=str(e),
        )
        return RedirectResponse(
            url=f"{settings.FRONTEND_URL}/settings?gbp_error=token_exchange_failed"
        )


async def _get_gbp_account_id(access_token: str) -> str | None:
    """
    Call Google My Business Account Management API to get the account ID.
    The account ID is needed for all subsequent GBP API calls.
    """
    try:
        credentials = Credentials(token=access_token)
        service = build(
            "mybusinessaccountmanagement",
            "v1",
            credentials=credentials,
            cache_discovery=False,
        )
        result = service.accounts().list().execute()
        accounts = result.get("accounts", [])

        if not accounts:
            return None

        # Return the first account's name (format: "accounts/12345")
        return accounts[0]["name"]
    except Exception as e:
        log.error("Failed to get GBP account ID", error=str(e))
        return None


async def _get_gbp_location_id(
    access_token: str,
    account_id: str,
) -> str | None:
    """
    Get the first location ID for the GBP account.
    Location ID is used to fetch reviews and post replies.
    """
    try:
        credentials = Credentials(token=access_token)
        service = build(
            "mybusinessbusinessinformation",
            "v1",
            credentials=credentials,
            cache_discovery=False,
        )
        result = (
            service.accounts()
            .locations()
            .list(parent=account_id)
            .execute()
        )
        locations = result.get("locations", [])

        if not locations:
            return None

        return locations[0]["name"]  # format: "locations/12345"
    except Exception as e:
        log.error("Failed to get GBP location ID", error=str(e))
        return None


@router.get("/status", response_model=GBPStatusResponse)
async def get_gbp_status(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Check if the business has connected their GBP account.
    Used by dashboard to show "Connect Google" or "Connected ✓".
    """
    if not current_user.business_id:
        return GBPStatusResponse(
            connected=False,
            gbp_account_id=None,
            connected_at=None,
        )

    result = await db.execute(
        select(Business).where(Business.id == current_user.business_id)
    )
    business = result.scalar_one_or_none()

    if not business:
        return GBPStatusResponse(
            connected=False,
            gbp_account_id=None,
            connected_at=None,
        )

    return GBPStatusResponse(
        connected=business.gbp_connected,
        gbp_account_id=business.gbp_account_id,
        connected_at=business.gbp_connected_at,
    )


@router.delete("/disconnect")
async def disconnect_gbp(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Disconnect GBP account.
    Deletes tokens from Key Vault and clears GBP fields on business.

    After this, Reverra stops fetching reviews for this business
    (Review Fetcher skips businesses with no gbp_account_id).
    """
    if not current_user.business_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No business found.",
        )

    # Delete tokens from Key Vault
    await delete_gbp_tokens(current_user.business_id)

    # Clear GBP fields from business record
    await db.execute(
        update(Business)
        .where(Business.id == current_user.business_id)
        .values(
            gbp_account_id=None,
            gbp_location_id=None,
            gbp_connected_at=None,
        )
    )

    log.info("GBP disconnected", business_id=str(current_user.business_id))

    return {"message": "Google Business Profile disconnected successfully."}
