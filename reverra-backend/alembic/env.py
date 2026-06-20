"""
alembic/env.py
───────────────
Alembic migration environment.
Connects to PostgreSQL and runs schema migrations.

Usage:
    # Create a new migration after changing models:
    alembic revision --autogenerate -m "add phone to users"

    # Apply all pending migrations:
    alembic upgrade head

    # Roll back one migration:
    alembic downgrade -1

    # See current migration state:
    alembic current
"""

import os
import sys
from logging.config import fileConfig
from sqlalchemy import engine_from_config, pool
from alembic import context

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Import all models so Alembic can detect schema changes
from app.db.models.business import Business, User, Subscription
from app.db.models.review import Review, DailyReport
from app.db.base import Base
from app.core.config import settings

# Alembic config object
config = context.config

# Set database URL from settings (sync driver for Alembic)
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL_SYNC)

# Configure logging
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Target metadata for autogenerate
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations without a DB connection (generates SQL only)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,  # detect column type changes
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations with a live DB connection."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,  # no pooling for migrations
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
