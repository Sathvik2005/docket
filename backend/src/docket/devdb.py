"""SQLite dev database: `python -m docket.devdb` creates the schema (idempotent).

Use with DOCKET_DATABASE_URL=sqlite:///./docket-dev.db, then run the seed.
"""

from docket.core.config import get_settings
from docket.core.db import get_engine
from docket.core.sqlite_compat import create_schema, is_sqlite


def main() -> None:
    engine = get_engine()
    if not is_sqlite(engine):
        raise SystemExit(
            "devdb only applies to sqlite URLs; use `alembic upgrade head` for Postgres"
        )
    create_schema(engine)
    print(f"SQLite schema ready: {get_settings().database_url}")


if __name__ == "__main__":
    main()
