"""b001 applies and reverts cleanly on top of the core migrations, leaving their tables alone."""

import uuid

from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from ..conftest import ADMIN_URL, alembic_config

SIM_TABLES = {"sim_claims", "sim_idempotency_records", "sim_scenarios", "sim_request_log"}


def test_b001_upgrade_downgrade_round_trip() -> None:
    name = f"intakeflow_simmig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    try:
        cfg = alembic_config(url)
        command.upgrade(cfg, "b001")
        engine = create_engine(url)
        assert set(inspect(engine).get_table_names()) >= SIM_TABLES
        command.downgrade(cfg, "0001")
        tables = set(inspect(engine).get_table_names())
        assert not SIM_TABLES & tables
        assert {"tenants", "users"} <= tables
        command.upgrade(cfg, "b001")
        assert set(inspect(engine).get_table_names()) >= SIM_TABLES
        engine.dispose()
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
