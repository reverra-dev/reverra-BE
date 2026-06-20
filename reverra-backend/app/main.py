"""
app/main.py
────────────
FastAPI application entry point.

This file:
1. Creates the FastAPI app instance
2. Adds all middleware (CORS, logging, error handling)
3. Registers all API routers
4. Handles startup and shutdown events (DB connections, Redis)
5. Adds a health check endpoint

Run locally with:
    uvicorn app.main:app --reload --port 8000

The --reload flag restarts the server on code changes.
In production, use: uvicorn app.main:app --workers 4
"""

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager
import structlog
import time

from app.core.config import settings
from app.api.v1.router import api_router
from app.services.cache import get_redis, close_redis

log = structlog.get_logger()


# ── Lifespan (startup + shutdown) ──────────────────────────────
# Using lifespan context manager (modern FastAPI pattern)
# Replaces deprecated @app.on_event("startup")

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Runs on startup: initialize connections.
    Runs on shutdown: close connections cleanly.

    yield separates startup (before) from shutdown (after).
    """
    # ── Startup ──────────────────────────────────────────────
    log.info("Starting Reverra Backend", env=settings.APP_ENV)

    # Initialize Redis connection pool
    await get_redis()
    log.info("Redis connection pool initialized")

    # Verify DB is reachable
    try:
        from app.db.base import engine
        async with engine.connect() as conn:
            await conn.execute(__import__("sqlalchemy").text("SELECT 1"))
        log.info("PostgreSQL connection verified")
    except Exception as e:
        log.error("PostgreSQL connection failed on startup", error=str(e))
        # Don't crash on startup — DB might be temporarily unavailable
        # Health check will catch this

    yield  # App is running

    # ── Shutdown ─────────────────────────────────────────────
    log.info("Shutting down Reverra Backend")
    await close_redis()
    log.info("Redis connections closed")


# ── App instance ───────────────────────────────────────────────

app = FastAPI(
    title="Reverra Backend API",
    description="AI-powered reputation management for local businesses",
    version="1.0.0",
    # Disable docs in production — don't expose API schema publicly
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    lifespan=lifespan,
)


# ── CORS middleware ────────────────────────────────────────────
# Allows the Next.js frontend to call this API from the browser
# In production, only allow your actual frontend domain

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,   # Required for cookies (httpOnly JWT)
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "stripe-signature"],
)


# ── Request logging middleware ─────────────────────────────────
# Logs every request with method, path, status code, and duration
# Essential for debugging production issues

@app.middleware("http")
async def log_requests(request: Request, call_next):
    start_time = time.time()

    # Don't log health checks (noisy in logs)
    if request.url.path == "/health":
        return await call_next(request)

    response = await call_next(request)

    duration_ms = round((time.time() - start_time) * 1000, 2)

    log.info(
        "HTTP request",
        method=request.method,
        path=request.url.path,
        status_code=response.status_code,
        duration_ms=duration_ms,
        # Don't log the full URL — may contain sensitive query params
    )

    return response


# ── Global error handler ───────────────────────────────────────
# Catches any unhandled exceptions and returns a clean JSON error
# rather than an ugly 500 HTML page

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    log.error(
        "Unhandled exception",
        path=request.url.path,
        method=request.method,
        error=str(exc),
        error_type=type(exc).__name__,
    )

    if settings.DEBUG:
        # In development: show the actual error for debugging
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": str(exc), "type": type(exc).__name__},
        )
    else:
        # In production: never expose error details
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An internal error occurred. Our team has been notified."},
        )


# ── Routers ────────────────────────────────────────────────────
app.include_router(api_router)


# ── Health check ───────────────────────────────────────────────
# Used by Azure Container Apps to verify the service is healthy
# Returns 200 if DB and Redis are reachable, 503 otherwise

@app.get("/health", tags=["Health"])
async def health_check():
    """
    Health check endpoint.
    Azure Container Apps pings this every 30 seconds.
    If it returns non-200, Azure restarts the container.
    """
    health = {"status": "ok", "services": {}}

    # Check PostgreSQL
    try:
        from app.db.base import engine
        import sqlalchemy
        async with engine.connect() as conn:
            await conn.execute(sqlalchemy.text("SELECT 1"))
        health["services"]["postgresql"] = "ok"
    except Exception as e:
        health["services"]["postgresql"] = f"error: {str(e)}"
        health["status"] = "degraded"

    # Check Redis
    try:
        redis = await get_redis()
        await redis.ping()
        health["services"]["redis"] = "ok"
    except Exception as e:
        health["services"]["redis"] = f"error: {str(e)}"
        health["status"] = "degraded"

    status_code = 200 if health["status"] == "ok" else 503

    return JSONResponse(content=health, status_code=status_code)


# ── Root ───────────────────────────────────────────────────────
@app.get("/", tags=["Root"])
async def root():
    return {
        "name": "Reverra Backend API",
        "version": "1.0.0",
        "docs": "/docs" if settings.DEBUG else "disabled in production",
    }
