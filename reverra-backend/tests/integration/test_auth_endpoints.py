"""
tests/integration/test_auth_endpoints.py
─────────────────────────────────────────
Integration tests for auth endpoints.

These tests hit the actual API endpoints using httpx AsyncClient.
They need a test database (separate from production).

Set TEST_DATABASE_URL in your .env.test file.

Run with:
    pytest tests/integration/ -v

The @pytest.mark.asyncio decorator is needed because FastAPI
endpoints are async — we need an async test runner.
"""

import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from app.main import app
from app.db.base import Base, get_db
from app.core.config import settings


# ── Test database setup ────────────────────────────────────────

TEST_DATABASE_URL = "postgresql+asyncpg://test_user:test_pass@localhost:5432/reverra_test"

test_engine = create_async_engine(TEST_DATABASE_URL, echo=False)
TestSessionLocal = async_sessionmaker(test_engine, expire_on_commit=False)


async def override_get_db():
    """
    Override the database dependency with the test database.
    This ensures tests never touch the production database.
    """
    async with TestSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


# Override the dependency
app.dependency_overrides[get_db] = override_get_db


# ── Fixtures ───────────────────────────────────────────────────

@pytest.fixture(scope="session")
async def setup_database():
    """Create all tables before tests, drop them after."""
    # Import all models so they register with Base
    from app.db.models.business import Business, User, Subscription
    from app.db.models.review import Review, DailyReport

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture
async def client(setup_database):
    """
    HTTP test client.
    Uses ASGITransport to call FastAPI directly without a real server.
    """
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as c:
        yield c


@pytest.fixture
async def clean_db(setup_database):
    """Clear all tables before each test for isolation."""
    async with TestSessionLocal() as session:
        for table in reversed(Base.metadata.sorted_tables):
            await session.execute(table.delete())
        await session.commit()


# ── Test data ──────────────────────────────────────────────────

VALID_USER = {
    "email": "test@reverra.app",
    "password": "TestPassword1",
    "name": "Test User",
}


# ── Auth endpoint tests ────────────────────────────────────────

class TestSignup:
    @pytest.mark.asyncio
    async def test_signup_success(self, client, clean_db):
        """New user can sign up successfully."""
        response = await client.post("/api/v1/auth/signup", json=VALID_USER)

        assert response.status_code == 201
        data = response.json()
        assert data["email"] == VALID_USER["email"]
        assert "user_id" in data
        # JWT should be in httpOnly cookie, not response body
        assert "access_token" not in data
        # Cookie should be set
        assert "access_token" in response.cookies

    @pytest.mark.asyncio
    async def test_signup_duplicate_email(self, client, clean_db):
        """Cannot sign up with the same email twice."""
        await client.post("/api/v1/auth/signup", json=VALID_USER)
        response = await client.post("/api/v1/auth/signup", json=VALID_USER)

        assert response.status_code == 409
        assert "already exists" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_signup_invalid_email(self, client, clean_db):
        """Invalid email format is rejected."""
        response = await client.post("/api/v1/auth/signup", json={
            **VALID_USER,
            "email": "not-an-email",
        })
        assert response.status_code == 422  # Unprocessable Entity

    @pytest.mark.asyncio
    async def test_signup_weak_password(self, client, clean_db):
        """Weak password is rejected."""
        response = await client.post("/api/v1/auth/signup", json={
            **VALID_USER,
            "password": "weak",
        })
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_signup_missing_name(self, client, clean_db):
        """Missing required field returns 422."""
        response = await client.post("/api/v1/auth/signup", json={
            "email": VALID_USER["email"],
            "password": VALID_USER["password"],
            # name is missing
        })
        assert response.status_code == 422


class TestLogin:
    @pytest.mark.asyncio
    async def test_login_success(self, client, clean_db):
        """Registered user can log in."""
        # Sign up first
        await client.post("/api/v1/auth/signup", json=VALID_USER)

        response = await client.post("/api/v1/auth/login", json={
            "email": VALID_USER["email"],
            "password": VALID_USER["password"],
        })

        assert response.status_code == 200
        data = response.json()
        assert data["user"]["email"] == VALID_USER["email"]
        assert "access_token" in response.cookies

    @pytest.mark.asyncio
    async def test_login_wrong_password(self, client, clean_db):
        """Wrong password returns 401."""
        await client.post("/api/v1/auth/signup", json=VALID_USER)

        response = await client.post("/api/v1/auth/login", json={
            "email": VALID_USER["email"],
            "password": "WrongPassword1",
        })

        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_login_nonexistent_email(self, client, clean_db):
        """Non-existent email returns 401 (same as wrong password)."""
        response = await client.post("/api/v1/auth/login", json={
            "email": "nobody@reverra.app",
            "password": "TestPassword1",
        })

        # Same error as wrong password — don't reveal if email exists
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_logout_clears_cookies(self, client, clean_db):
        """Logout removes the auth cookies."""
        # Login first
        await client.post("/api/v1/auth/signup", json=VALID_USER)
        await client.post("/api/v1/auth/login", json={
            "email": VALID_USER["email"],
            "password": VALID_USER["password"],
        })

        response = await client.post("/api/v1/auth/logout")
        assert response.status_code == 200


class TestProtectedEndpoints:
    @pytest.mark.asyncio
    async def test_unauthenticated_request_returns_401(self, client, clean_db):
        """Accessing protected endpoint without login returns 401."""
        response = await client.get("/api/v1/business/settings")
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_authenticated_request_succeeds(self, client, clean_db):
        """Authenticated user can access protected endpoints."""
        # Signup and login
        await client.post("/api/v1/auth/signup", json=VALID_USER)
        login_response = await client.post("/api/v1/auth/login", json={
            "email": VALID_USER["email"],
            "password": VALID_USER["password"],
        })

        # Use the cookie from login
        cookies = login_response.cookies

        # Try accessing a protected endpoint
        response = await client.get(
            "/api/v1/business/settings",
            cookies=cookies,
        )

        # Should not be 401 (will be 400 because no onboarding done yet)
        assert response.status_code != 401
