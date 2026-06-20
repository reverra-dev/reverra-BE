"""
scripts/init_db.py
───────────────────
Creates all database tables from SQLAlchemy models.

Run this once on a fresh database:
    python scripts/init_db.py

For subsequent schema changes, use Alembic migrations:
    alembic revision --autogenerate -m "description"
    alembic upgrade head
"""

import asyncio
import sys
import os

# Add parent directory to path so we can import app modules
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.base import engine, Base

# Import all models so SQLAlchemy knows about them
# Each import registers the model with Base.metadata
from app.db.models.business import Business, User, Subscription
from app.db.models.review import Review, DailyReport


async def create_tables():
    print("Creating database tables...")

    async with engine.begin() as conn:
        # Create all tables that don't exist yet
        # checkfirst=True: skip tables that already exist
        await conn.run_sync(Base.metadata.create_all, checkfirst=True)

    print("✓ Tables created successfully")
    print("\nTables created:")
    for table in Base.metadata.sorted_tables:
        print(f"  - {table.name}")


if __name__ == "__main__":
    asyncio.run(create_tables())
