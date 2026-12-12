"""Migrations run from an empty database, round-trip, and match the ORM models."""

import uuid

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

# Only the central registry is imported, so a model missing from it shows up as a diff.
import intakeflow.models  # noqa: F401
from intakeflow.core.db import Base

from .conftest import ADMIN_URL, alembic_config


def test_upgrade_downgrade_upgrade_on_empty_database() -> None:
    name = f"intakeflow_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    try:
        cfg = alembic_config(url)
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "base")
        engine = create_engine(url)
        assert set(inspect(engine).get_table_names()) == {"alembic_version"}
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
        assert diff == [], f"models and migrations differ: {diff}"
        engine.dispose()
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def test_model_registry_covers_every_migrated_table(migrated: str) -> None:
    """In a fresh interpreter, `intakeflow.models` alone must register every table.

    (In-process checks can be fooled by test modules importing models directly.)
    """
    import os
    import subprocess
    import sys

    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "import intakeflow.models; from intakeflow.core.db import Base; "
            "print('\\n'.join(sorted(Base.metadata.tables)))",
        ],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ},
    ).stdout.split()
    engine = create_engine(migrated)
    migrated_tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
    engine.dispose()
    assert migrated_tables == set(out)
