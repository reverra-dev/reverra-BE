"""
app/core/config.py
──────────────────
Loads all environment variables using Pydantic Settings.
Pydantic validates every value on startup — if a required variable
is missing, the app crashes immediately with a clear error message
rather than failing silently at runtime.

Usage anywhere in the app:
    from app.core.config import settings
    print(settings.DATABASE_URL)
"""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import AnyHttpUrl, field_validator
from typing import List


class Settings(BaseSettings):
    # ── App ──────────────────────────────────────────────────
    APP_NAME: str = "Reverra Backend"
    APP_ENV: str = "development"
    APP_URL: str = "http://localhost:8000"
    FRONTEND_URL: str = "http://localhost:3000"
    SECRET_KEY: str
    DEBUG: bool = False

    # ── CORS — which origins can call the API ─────────────────
    # In development: localhost:3000 (Next.js)
    # In production: your actual frontend domain
    ALLOWED_ORIGINS: List[str] = [
        "http://localhost:3000",
        "https://reverra.app",
    ]

    # ── Database ──────────────────────────────────────────────
    # asyncpg driver for async SQLAlchemy (used in FastAPI endpoints)
    DATABASE_URL: str
    # psycopg2 driver for Alembic migrations (sync only)
    DATABASE_URL_SYNC: str

    # ── Redis ─────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379"
    REDIS_PASSWORD: str = ""

    # Cache TTLs (seconds)
    CACHE_TTL_REVIEWS: int = 300        # 5 minutes
    CACHE_TTL_SUMMARY: int = 300        # 5 minutes
    CACHE_TTL_SETTINGS: int = 600       # 10 minutes
    CACHE_TTL_GBP_STATE: int = 600      # 10 minutes (OAuth CSRF state)

    # ── Azure Entra ID ────────────────────────────────────────
    AZURE_TENANT_ID: str
    AZURE_CLIENT_ID: str
    AZURE_CLIENT_SECRET: str

    # ── Azure Key Vault ───────────────────────────────────────
    AZURE_KEYVAULT_URL: str

    # ── Azure Service Bus ─────────────────────────────────────
    AZURE_SERVICE_BUS_CONNECTION_STRING: str
    AZURE_SERVICE_BUS_REVIEW_TOPIC: str = "review.new"
    AZURE_SERVICE_BUS_NOTIFICATION_TOPIC: str = "notification.send"
    AZURE_SERVICE_BUS_REPORT_TOPIC: str = "report.send"

    # ── Google OAuth ──────────────────────────────────────────
    GOOGLE_CLIENT_ID: str
    GOOGLE_CLIENT_SECRET: str
    GOOGLE_REDIRECT_URI: str
    # Scopes needed to read reviews and post replies
    GOOGLE_SCOPES: List[str] = [
        "https://www.googleapis.com/auth/business.manage",
        "openid",
        "email",
    ]

    # ── Stripe ────────────────────────────────────────────────
    STRIPE_SECRET_KEY: str
    STRIPE_WEBHOOK_SECRET: str
    STRIPE_STARTER_PRICE_ID: str
    STRIPE_PRO_PRICE_ID: str
    STRIPE_AGENCY_PRICE_ID: str

    # ── Resend (email) ────────────────────────────────────────
    RESEND_API_KEY: str
    RESEND_FROM_EMAIL: str = "hello@reverra.app"

    # ── JWT ───────────────────────────────────────────────────
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # ── Rate limiting (manual triggers) ──────────────────────
    RATE_LIMIT_FETCH_REVIEWS_SECONDS: int = 600   # once per 10 min
    RATE_LIMIT_GENERATE_REPORT_SECONDS: int = 3600 # once per hour

    # ── Pydantic config ───────────────────────────────────────
    # Tells Pydantic to read from .env file automatically
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
    )


# lru_cache means Settings() is only instantiated once
# All imports share the same instance — no repeated file reads
@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
