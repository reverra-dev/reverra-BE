# Reverra Backend

FastAPI backend service for Reverra — AI-powered reputation management for local businesses.

## Tech Stack

- **Framework:** FastAPI (Python 3.12)
- **Database:** PostgreSQL via SQLAlchemy (async)
- **Cache:** Redis
- **Auth:** JWT (httpOnly cookies) + Azure Entra ID
- **Queue:** Azure Service Bus
- **Secrets:** Azure Key Vault
- **Payments:** Stripe

---

## Local Setup (Day 1 — all 3 devs do this together)

### Prerequisites

- Python 3.12+
- PostgreSQL 15+ running locally
- Redis running locally
- Git

### 1. Clone and set up virtual environment

```bash
git clone https://github.com/your-org/reverra-backend.git
cd reverra-backend

# Create virtual environment
python -m venv venv

# Activate it
# Mac/Linux:
source venv/bin/activate
# Windows:
venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Set up environment variables

```bash
cp .env.example .env
# Edit .env with your actual values
# Ask Dev 1 for the shared secrets via 1Password
```

### 3. Create local PostgreSQL database

```bash
psql -U postgres
CREATE DATABASE reverra_db;
CREATE USER reverra_user WITH PASSWORD 'your_password';
GRANT ALL PRIVILEGES ON DATABASE reverra_db TO reverra_user;
\q
```

### 4. Create database tables

```bash
python scripts/init_db.py
```

You should see:
```
Creating database tables...
✓ Tables created successfully

Tables created:
  - businesses
  - users
  - subscriptions
  - reviews
  - daily_reports
```

### 5. Start Redis locally

```bash
# Mac (with Homebrew):
brew services start redis

# Ubuntu:
sudo service redis-server start

# Verify Redis is running:
redis-cli ping
# Should return: PONG
```

### 6. Run the development server

```bash
uvicorn app.main:app --reload --port 8000
```

You should see:
```
INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)
INFO:     Started reloader process
```

### 7. Verify everything works

Open your browser at:
- **API docs:** http://localhost:8000/docs
- **Health check:** http://localhost:8000/health

Health check should return:
```json
{
  "status": "ok",
  "services": {
    "postgresql": "ok",
    "redis": "ok"
  }
}
```

---

## Project Structure

```
reverra-backend/
├── app/
│   ├── main.py                    # FastAPI app, middleware, startup
│   ├── api/
│   │   └── v1/
│   │       ├── router.py          # Master router — registers all endpoints
│   │       └── endpoints/
│   │           ├── auth.py        # Signup, login, logout, refresh, invite
│   │           ├── gbp.py         # Google Business Profile OAuth
│   │           ├── business.py    # Onboarding, settings, reviews, reports
│   │           ├── billing.py     # Stripe checkout + webhook
│   │           └── triggers.py    # Manual Service Bus triggers
│   ├── core/
│   │   ├── config.py              # All environment variables (Pydantic Settings)
│   │   └── security.py            # JWT creation/verification, password hashing
│   ├── db/
│   │   ├── base.py                # SQLAlchemy engine, session, get_db dependency
│   │   └── models/
│   │       ├── business.py        # Business, User, Subscription models
│   │       └── review.py          # Review, DailyReport models
│   ├── middleware/
│   │   └── auth.py                # get_current_user, require_admin, etc.
│   ├── schemas/
│   │   ├── auth.py                # Request/response schemas for auth
│   │   └── business.py            # Request/response schemas for business
│   └── services/
│       ├── cache.py               # Redis cache helpers
│       ├── keyvault.py            # Azure Key Vault (GBP token storage)
│       └── servicebus.py          # Azure Service Bus publisher
├── tests/
│   ├── unit/
│   │   └── test_auth.py           # JWT and password hashing tests
│   └── integration/
│       └── test_auth_endpoints.py # API endpoint tests
├── scripts/
│   └── init_db.py                 # Create all DB tables
├── alembic/                       # Database migrations
├── Dockerfile                     # Container build for Azure
├── requirements.txt
└── .env.example
```

---

## API Endpoints

All endpoints are prefixed with `/api/v1/`

### Auth
| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/auth/signup` | — | Create account |
| POST | `/auth/login` | — | Login, get JWT cookie |
| POST | `/auth/logout` | ✓ | Clear JWT cookies |
| POST | `/auth/refresh` | ✓ | Refresh access token |
| POST | `/auth/invite` | Admin | Invite team member |

### Google Business Profile
| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/gbp/connect` | Admin | Get Google OAuth URL |
| GET | `/gbp/callback` | — | Google redirects here |
| GET | `/gbp/status` | ✓ | Check if GBP connected |
| DELETE | `/gbp/disconnect` | Admin | Disconnect GBP account |

### Business
| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/business/onboard` | ✓ | First-time setup |
| GET | `/business/settings` | ✓ | Get settings |
| PATCH | `/business/settings` | Admin | Update settings |
| GET | `/business/reviews` | ✓ | Paginated review list |
| GET | `/business/reviews/{id}` | ✓ | Single review detail |
| GET | `/business/reports/daily` | ✓ | Daily reports list |
| GET | `/business/dashboard/summary` | ✓ | Dashboard stats |

### Billing
| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/billing/checkout` | ✓ | Create Stripe Checkout |
| POST | `/billing/webhook` | Stripe sig | Handle payment events |

### Triggers
| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/triggers/fetch-reviews` | Admin | Manual review fetch |
| POST | `/triggers/generate-report` | Admin | Manual report email |

---

## Running Tests

```bash
# Unit tests only (no DB needed, fast)
pytest tests/unit/ -v

# Integration tests (needs test DB)
# First create test DB:
# psql -U postgres -c "CREATE DATABASE reverra_test;"
pytest tests/integration/ -v

# All tests
pytest -v

# With coverage report
pytest --cov=app --cov-report=term-missing
```

---

## Database Migrations

After changing any model:

```bash
# Generate migration
alembic revision --autogenerate -m "describe your change"

# Apply migration
alembic upgrade head

# Roll back one step
alembic downgrade -1
```

---

## Deployment to Azure Container Apps

```bash
# Build Docker image
docker build -t reverra-backend:latest .

# Tag and push to Azure Container Registry
az acr login --name reverraacrregistry
docker tag reverra-backend:latest reverraacrregistry.azurecr.io/backend:latest
docker push reverraacrregistry.azurecr.io/backend:latest

# Azure Container Apps will auto-deploy on push
# (set up continuous deployment in Azure Portal)
```

---

## Key Implementation Notes for Dev 1

**GBP OAuth is the most critical flow.** Test it end-to-end with a real Google account on Day 3 before moving to anything else.

**JWT tokens are in httpOnly cookies** — not Authorization headers. The frontend doesn't need to do anything special; the browser sends the cookie automatically.

**Redis cache failures must never crash the app.** All cache operations are wrapped in try/except and return None on failure — the endpoint falls through to PostgreSQL.

**Stripe webhook must return 200 quickly.** If processing takes more than 5 seconds, Stripe retries and you process the same event twice. The `_handle_checkout_completed` function is idempotent — safe to run twice.

**Service Bus key names for GBP tokens** must exactly match what the Review Fetcher expects:
- `gbp-access-{business_id_without_hyphens}`
- `gbp-refresh-{business_id_without_hyphens}`
