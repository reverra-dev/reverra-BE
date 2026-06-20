"""
app/db/base.py
──────────────
Sets up the async SQLAlchemy engine and session factory.

Why async? FastAPI is fully async. If we used sync SQLAlchemy,
every DB query would block the event loop — meaning while one
request waits for PostgreSQL, no other request can be served.
Async SQLAlchemy + asyncpg driver solves this completely.

How sessions work:
- Each HTTP request gets its own database session
- Session opens at start of request, closes at end
- If anything fails mid-request, session is rolled back automatically
- This is handled by the get_db() dependency below
"""

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    create_async_engine,
    async_sessionmaker,
)
from sqlalchemy.orm import DeclarativeBase
from app.core.config import settings


# ── Engine ────────────────────────────────────────────────────
# pool_size: max persistent connections kept open
# max_overflow: extra connections allowed when pool is full
# pool_pre_ping: test connection health before using it
#   (prevents "connection closed" errors after DB restarts)
engine = create_async_engine(
    settings.DATABASE_URL,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
    echo=settings.DEBUG,  # logs all SQL in development
)

# ── Session factory ───────────────────────────────────────────
# expire_on_commit=False: keep ORM objects accessible after commit
# Without this, accessing obj.field after session.commit() fails
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# ── Base class for all models ─────────────────────────────────
# All SQLAlchemy models inherit from this
class Base(DeclarativeBase):
    pass


# ── FastAPI dependency ────────────────────────────────────────
# Used in every endpoint as: db: AsyncSession = Depends(get_db)
# Automatically opens a session, yields it to the endpoint,
# then closes it — even if the endpoint raises an exception
async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
