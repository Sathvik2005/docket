"""Alembic environment. The database URL comes from INTAKEFLOW_DATABASE_URL (never alembic.ini)."""

import os

from alembic import context
from sqlalchemy import engine_from_config, pool

import intakeflow.models  # noqa: F401  (register every table)
from intakeflow.core.db import Base

config = context.config
url = config.get_main_option("sqlalchemy.url") or os.environ.get("INTAKEFLOW_DATABASE_URL")
if not url:
    raise RuntimeError("Set INTAKEFLOW_DATABASE_URL to run migrations")
config.set_main_option("sqlalchemy.url", url)
target_metadata = Base.metadata


def run_offline() -> None:
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    engine = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
