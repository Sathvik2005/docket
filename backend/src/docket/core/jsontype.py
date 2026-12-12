"""JSON column type: JSONB on Postgres, plain JSON elsewhere (SQLite dev mode)."""

from sqlalchemy import JSON
from sqlalchemy.dialects import postgresql

JSONB = JSON().with_variant(postgresql.JSONB(), "postgresql")
