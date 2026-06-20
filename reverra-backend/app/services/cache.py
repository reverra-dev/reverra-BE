"""
app/services/cache.py
──────────────────────
Redis cache service.

Used for:
1. Caching review lists and dashboard summary (5 min TTL)
2. Storing GBP OAuth state param (CSRF protection, 10 min TTL)
3. Rate limiting manual triggers (store last triggered timestamp)
4. Session data

Cache key naming convention:
    reviews:{business_id}:page:{page}:limit:{limit}
    summary:{business_id}
    settings:{business_id}
    gbp_state:{state_token}
    rate_limit:fetch_reviews:{business_id}
    rate_limit:generate_report:{business_id}
"""

import json
import uuid
from typing import Any, Optional
import redis.asyncio as aioredis
from app.core.config import settings
import structlog

log = structlog.get_logger()

# Global Redis connection pool
# Created once at startup, reused across all requests
_redis_client: Optional[aioredis.Redis] = None


async def get_redis() -> aioredis.Redis:
    """
    Get or create the Redis connection.
    Uses connection pool — efficient for concurrent requests.
    """
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(
            settings.REDIS_URL,
            password=settings.REDIS_PASSWORD or None,
            encoding="utf-8",
            decode_responses=True,
            max_connections=20,
        )
    return _redis_client


async def close_redis():
    """Call on app shutdown to close connections cleanly."""
    global _redis_client
    if _redis_client:
        await _redis_client.aclose()
        _redis_client = None


# ── Generic cache helpers ──────────────────────────────────────

async def cache_set(key: str, value: Any, ttl: int) -> None:
    """Store any JSON-serializable value in Redis with TTL (seconds)."""
    redis = await get_redis()
    try:
        await redis.setex(key, ttl, json.dumps(value, default=str))
    except Exception as e:
        # Cache failures must never crash the app
        # Log and continue — endpoint will just hit the DB
        log.warning("Cache set failed", key=key, error=str(e))


async def cache_get(key: str) -> Any | None:
    """
    Get a value from Redis.
    Returns None if key doesn't exist or Redis is unavailable.
    """
    redis = await get_redis()
    try:
        value = await redis.get(key)
        return json.loads(value) if value else None
    except Exception as e:
        log.warning("Cache get failed", key=key, error=str(e))
        return None


async def cache_delete(key: str) -> None:
    """Delete a key from Redis. Used for cache invalidation."""
    redis = await get_redis()
    try:
        await redis.delete(key)
    except Exception as e:
        log.warning("Cache delete failed", key=key, error=str(e))


async def cache_delete_pattern(pattern: str) -> None:
    """
    Delete all keys matching a pattern.
    Example: delete all cached pages for a business
        await cache_delete_pattern("reviews:{business_id}:*")
    """
    redis = await get_redis()
    try:
        keys = await redis.keys(pattern)
        if keys:
            await redis.delete(*keys)
    except Exception as e:
        log.warning("Cache pattern delete failed", pattern=pattern, error=str(e))


# ── Review cache ───────────────────────────────────────────────

def reviews_cache_key(
    business_id: uuid.UUID,
    page: int,
    limit: int,
    status: str = "all",
    stars: str = "all",
) -> str:
    return f"reviews:{business_id}:page:{page}:limit:{limit}:status:{status}:stars:{stars}"


async def invalidate_reviews_cache(business_id: uuid.UUID) -> None:
    """
    Called by AI Service (via Service Bus message) when a reply is posted.
    Clears all cached review pages for this business.
    """
    await cache_delete_pattern(f"reviews:{business_id}:*")
    await cache_delete(f"summary:{business_id}")
    log.info("Invalidated reviews cache", business_id=str(business_id))


# ── GBP OAuth state (CSRF protection) ─────────────────────────

async def store_oauth_state(state: str, user_id: uuid.UUID) -> None:
    """
    Store OAuth state token in Redis before redirecting to Google.
    Expires in 10 minutes — if callback takes longer, state is invalid.
    """
    redis = await get_redis()
    await redis.setex(
        f"gbp_state:{state}",
        settings.CACHE_TTL_GBP_STATE,
        str(user_id),
    )


async def verify_and_consume_oauth_state(
    state: str,
) -> uuid.UUID | None:
    """
    Verify state param from Google callback.
    Deletes the state after verifying — single use only.
    Returns user_id if valid, None if invalid/expired.
    """
    redis = await get_redis()
    key = f"gbp_state:{state}"
    user_id_str = await redis.get(key)

    if not user_id_str:
        return None

    # Delete immediately — state tokens are single use
    await redis.delete(key)

    try:
        return uuid.UUID(user_id_str)
    except ValueError:
        return None


# ── Rate limiting ──────────────────────────────────────────────

async def check_rate_limit(
    key: str,
    limit_seconds: int,
) -> tuple[bool, int]:
    """
    Check if an action is rate limited.

    Returns:
        (allowed: bool, retry_after_seconds: int)
        - allowed=True: action is allowed, proceed
        - allowed=False: rate limited, retry_after tells when to try again

    How it works:
        1. Try to set the key with NX (only set if not exists)
        2. If set succeeded: action allowed, key will expire after limit_seconds
        3. If set failed (key exists): action rate limited
    """
    redis = await get_redis()

    set_result = await redis.set(key, "1", ex=limit_seconds, nx=True)

    if set_result:
        return True, 0

    # Key exists — rate limited
    ttl = await redis.ttl(key)
    return False, max(ttl, 0)
