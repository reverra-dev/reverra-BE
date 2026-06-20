"""
app/services/keyvault.py
─────────────────────────
Azure Key Vault service for storing and reading secrets.

We use Key Vault for:
1. GBP OAuth tokens (access + refresh) per business
2. Could be extended for any other sensitive secrets

Key naming convention (MUST match what Review Fetcher expects):
- Access token:  gbp-access-{business_id}
- Refresh token: gbp-refresh-{business_id}

Why Key Vault instead of environment variables?
- Env vars are visible in logs, deployment configs, crash reports
- Key Vault is encrypted at rest, access is audit logged
- You can rotate secrets without redeploying the app
- Azure Managed Identity means no password needed to access vault
"""

import uuid
from azure.keyvault.secrets import SecretClient
from azure.identity import DefaultAzureCredential, ClientSecretCredential
from app.core.config import settings
import structlog

log = structlog.get_logger()


def _get_kv_client() -> SecretClient:
    """
    Create and return an authenticated Key Vault client.

    In production on Azure: uses DefaultAzureCredential which
    automatically uses the Container App's Managed Identity.
    No passwords needed — Azure handles authentication.

    In development: uses ClientSecretCredential with the
    AZURE_CLIENT_ID, AZURE_TENANT_ID, AZURE_CLIENT_SECRET
    from your .env file.

    DefaultAzureCredential tries multiple auth methods in order:
    1. Environment variables (dev)
    2. Managed Identity (production on Azure)
    3. Azure CLI (local development)
    """
    try:
        credential = DefaultAzureCredential()
    except Exception:
        # Fallback to explicit credentials in development
        credential = ClientSecretCredential(
            tenant_id=settings.AZURE_TENANT_ID,
            client_id=settings.AZURE_CLIENT_ID,
            client_secret=settings.AZURE_CLIENT_SECRET,
        )

    return SecretClient(
        vault_url=settings.AZURE_KEYVAULT_URL,
        credential=credential,
    )


# ── GBP Token storage ──────────────────────────────────────────

async def store_gbp_tokens(
    business_id: uuid.UUID,
    access_token: str,
    refresh_token: str,
) -> None:
    """
    Store GBP OAuth tokens in Key Vault after successful OAuth flow.

    Called by the GBP callback endpoint after Google returns tokens.

    Key names:
        gbp-access-{business_id}   → access token (expires 1 hour)
        gbp-refresh-{business_id}  → refresh token (long lived)

    Note: Key Vault key names cannot contain underscores.
    We use hyphens instead.
    """
    client = _get_kv_client()
    business_id_str = str(business_id).replace("-", "")

    access_key = f"gbp-access-{business_id_str}"
    refresh_key = f"gbp-refresh-{business_id_str}"

    try:
        # Store access token
        client.set_secret(access_key, access_token)
        log.info("Stored GBP access token", business_id=str(business_id))

        # Store refresh token
        client.set_secret(refresh_key, refresh_token)
        log.info("Stored GBP refresh token", business_id=str(business_id))

    except Exception as e:
        log.error(
            "Failed to store GBP tokens in Key Vault",
            business_id=str(business_id),
            error=str(e),
        )
        raise RuntimeError(f"Failed to store GBP tokens: {e}")


async def get_gbp_access_token(business_id: uuid.UUID) -> str | None:
    """
    Retrieve GBP access token from Key Vault.
    Returns None if not found (business hasn't connected GBP yet).
    """
    client = _get_kv_client()
    business_id_str = str(business_id).replace("-", "")
    key = f"gbp-access-{business_id_str}"

    try:
        secret = client.get_secret(key)
        return secret.value
    except Exception:
        return None


async def get_gbp_refresh_token(business_id: uuid.UUID) -> str | None:
    """
    Retrieve GBP refresh token from Key Vault.
    Returns None if not found.
    """
    client = _get_kv_client()
    business_id_str = str(business_id).replace("-", "")
    key = f"gbp-refresh-{business_id_str}"

    try:
        secret = client.get_secret(key)
        return secret.value
    except Exception:
        return None


async def delete_gbp_tokens(business_id: uuid.UUID) -> None:
    """
    Delete both GBP tokens from Key Vault.
    Called when business owner disconnects their Google account.
    """
    client = _get_kv_client()
    business_id_str = str(business_id).replace("-", "")

    for key in [
        f"gbp-access-{business_id_str}",
        f"gbp-refresh-{business_id_str}",
    ]:
        try:
            client.begin_delete_secret(key).result()
            log.info("Deleted Key Vault secret", key=key)
        except Exception as e:
            log.warning("Could not delete Key Vault secret", key=key, error=str(e))
