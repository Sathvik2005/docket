"""Test setup: a dedicated Postgres database, migrated from empty with Alembic.

Requires DOCKET_TEST_DATABASE_URL pointing at a server where the user can
create databases, defaults to the docker compose Postgres (superuser docket).
"""

import os
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

TEST_SECRET = "test-secret-" + "x" * 32
ADMIN_URL = os.environ.get(
    "DOCKET_TEST_DATABASE_URL",
    "postgresql+psycopg://docket:docket@localhost:5432/postgres",
)


@pytest.fixture(scope="session")
def database_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    if ADMIN_URL.startswith("sqlite"):  # dev mode: no Postgres needed (see core/sqlite_compat)
        yield f"sqlite:///{tmp_path_factory.mktemp('db') / 'test.db'}"
        return
    name = f"docket_test_{uuid.uuid4().hex[:8]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    except Exception as exc:
        pytest.exit(f"Postgres not available at DOCKET_TEST_DATABASE_URL: {exc}", 2)
    url = make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    yield url
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def alembic_config(url: str) -> Config:
    here = os.path.dirname(os.path.dirname(__file__))
    cfg = Config(os.path.join(here, "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture(scope="session")
def migrated(database_url: str) -> str:
    if database_url.startswith("sqlite"):
        from docket.core.db import make_engine
        from docket.core.sqlite_compat import create_schema

        create_schema(make_engine(database_url))
        return database_url
    command.upgrade(alembic_config(database_url), "head")
    return database_url


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, migrated: str, tmp_path: object) -> None:
    from docket.core import config, db, redis

    monkeypatch.setenv("DOCKET_ENVIRONMENT", "test")
    monkeypatch.setenv("DOCKET_DATABASE_URL", migrated)
    monkeypatch.setenv("DOCKET_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DOCKET_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("DOCKET_RETRY_BASE_S", "0.001")
    monkeypatch.setenv("DOCKET_RETRY_CAP_S", "0.002")
    monkeypatch.setenv(
        "DOCKET_REDIS_URL",
        os.environ.get("DOCKET_TEST_REDIS_URL", "redis://localhost:6379/15"),
    )
    for fn in (
        config.get_settings,
        db.get_engine,
        db.get_sessionmaker,
        redis.get_redis,
        redis.get_blocking_redis,
    ):
        fn.cache_clear()


@pytest.fixture
def client(env: None) -> Iterator[TestClient]:
    from docket.main import create_app

    with TestClient(create_app(), raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def seeded(env: None) -> None:
    from docket.core.db import get_sessionmaker
    from docket.seed import seed

    with get_sessionmaker().begin() as s:
        seed(s)
