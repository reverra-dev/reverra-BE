"""
app/api/v1/router.py
─────────────────────
Master API router for v1.
Registers all endpoint routers with their prefixes.

All routes will be available at: /api/v1/{prefix}/{path}
Example: /api/v1/auth/login, /api/v1/gbp/connect
"""

from fastapi import APIRouter
from app.api.v1.endpoints import auth, gbp, business, billing, triggers

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(auth.router)
api_router.include_router(gbp.router)
api_router.include_router(business.router)
api_router.include_router(billing.router)
api_router.include_router(triggers.router)
