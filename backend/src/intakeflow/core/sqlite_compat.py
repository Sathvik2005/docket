"""SQLite dev mode: lets the whole stack run without Postgres.

Not for production. SQLite allows one writer at a time, so row locks / SKIP LOCKED are
unnecessary and advisory locks become no-ops. Transactions are deferred (an IMMEDIATE lock would
deadlock the independent audit writes); run a single worker in this mode. The schema is built
from the models (not Alembic) and the append-only / immutability triggers are re-created in
SQLite syntax.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, Table, event, text
from sqlalchemy import types as sqltypes
from sqlalchemy.dialects import sqlite
from sqlalchemy.dialects.sqlite.pysqlite import SQLiteDialect_pysqlite
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql import functions


class _UTCDateTime(sqlite.DATETIME):
    """Store UTC, return timezone-aware UTC (SQLite has no tz-aware type)."""

    def bind_processor(self, dialect: Any) -> Any:
        base = super().bind_processor(dialect)

        def process(value: Any) -> Any:
            if isinstance(value, datetime) and value.tzinfo is not None:
                value = value.astimezone(UTC).replace(tzinfo=None)
            return base(value) if base else value

        return process

    def result_processor(self, dialect: Any, coltype: Any) -> Any:
        base = super().result_processor(dialect, coltype)

        def process(value: Any) -> Any:
            v = base(value) if base else value
            if isinstance(v, datetime) and v.tzinfo is None:
                v = v.replace(tzinfo=UTC)
            return v

        return process


SQLiteDialect_pysqlite.colspecs = {
    **SQLiteDialect_pysqlite.colspecs,
    sqltypes.DateTime: _UTCDateTime,
}


@compiles(functions.now, "sqlite")
def _sqlite_now(element: Any, compiler: Any, **kw: Any) -> str:
    # Same text format SQLAlchemy stores datetimes in (microseconds), so string comparison and
    # keyset pagination agree with server-side defaults. CURRENT_TIMESTAMP has no fraction.
    return "STRFTIME('%Y-%m-%d %H:%M:%f000', 'now')"


def is_sqlite(bind: Any) -> bool:
    return bool(bind.dialect.name == "sqlite")


def configure_engine(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: Any, _rec: Any) -> None:
        dbapi_conn.isolation_level = None  # we emit BEGIN ourselves
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute(
            "PRAGMA synchronous=NORMAL"
        )  # dev mode: faster commits, still crash-safe in WAL
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN")


def _copy_partial_index_predicates(tables: Any) -> None:
    for table in tables:
        for idx in table.indexes:
            where = idx.dialect_options["postgresql"].get("where")
            if where is not None:
                idx.dialect_options["sqlite"]["where"] = where


def _abort(name: str, table: str, event_: str, msg: str, when: str = "") -> str:
    cond = f"WHEN {when} " if when else ""
    return (
        f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE {event_} ON {table} {cond}"
        f"BEGIN SELECT RAISE(ABORT, '{msg}'); END"
    )


def _triggers(tables: dict[str, Table]) -> list[str]:
    fc_cols = [c.name for c in tables["field_corrections"].columns if c.name != "revalidation"]
    fc_same = " AND ".join(f"NEW.{c} IS OLD.{c}" for c in fc_cols)
    er_cols = [c.name for c in tables["extraction_results"].columns if c.name != "is_current"]
    er_same = " AND ".join(f"NEW.{c} IS OLD.{c}" for c in er_cols)
    ev_cols = [
        c.name
        for c in tables["mortgage_events"].columns
        if c.name not in ("verification_status", "verified_by", "verified_at")
    ]
    ev_same = " AND ".join(f"NEW.{c} IS OLD.{c}" for c in ev_cols)
    rv_cols = (
        "definition",
        "config_hash",
        "guideline_section_id",
        "effective_from",
        "effective_to",
        "version_number",
        "rule_id",
    )
    rv_changed = " OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in rv_cols)
    append_only = [
        _abort(f"{t}_no_{op.lower()}", t, op, f"{t} is append-only")
        for t in (
            "event_evidence",
            "temporal_facts",
            "fact_corrections",
            "mortgage_events",
            "rule_evaluations",
            "workflow_outcomes",
            "ai_dataset_versions",
            "replay_case_results",
            "release_records",
            "ai_dataset_examples",
        )
        for op in ("UPDATE", "DELETE")
        if not (t == "mortgage_events" and op == "UPDATE")
    ]
    return [
        *append_only,
        _abort(
            "rule_versions_guard",
            "rule_versions",
            "UPDATE",
            "rule version content is frozen once submitted",
            f"OLD.status <> 'draft' AND ({rv_changed})",
        ),
        _abort(
            "rule_versions_no_delete", "rule_versions", "DELETE", "rule versions are append-only"
        ),
        _abort(
            "mortgage_events_guard",
            "mortgage_events",
            "UPDATE",
            "mortgage_events is append-only (only verification may change)",
            f"NOT ({ev_same})",
        ),
        _abort("audit_events_no_update", "audit_events", "UPDATE", "audit_events is append-only"),
        _abort("audit_events_no_delete", "audit_events", "DELETE", "audit_events is append-only"),
        _abort("extracted_fields_no_update", "extracted_fields", "UPDATE", "append-only"),
        _abort("extracted_fields_no_delete", "extracted_fields", "DELETE", "append-only"),
        _abort("extraction_results_no_delete", "extraction_results", "DELETE", "append-only"),
        _abort(
            "extraction_results_only_current",
            "extraction_results",
            "UPDATE",
            "extraction results are append-only (only is_current may change)",
            f"NOT ({er_same})",
        ),
        _abort("review_decisions_no_update", "review_decisions", "UPDATE", "append-only"),
        _abort("review_decisions_no_delete", "review_decisions", "DELETE", "append-only"),
        _abort("field_corrections_no_delete", "field_corrections", "DELETE", "append-only"),
        _abort(
            "field_corrections_guard",
            "field_corrections",
            "UPDATE",
            "field_corrections is append-only",
            f"NOT (OLD.revalidation = '{{}}' AND {fc_same})",
        ),
        _abort(
            "schema_versions_no_delete",
            "schema_versions",
            "DELETE",
            "schema version is not deletable",
            "OLD.status <> 'draft'",
        ),
        _abort(
            "schema_versions_guard",
            "schema_versions",
            "UPDATE",
            "schema version immutable or status transition not allowed",
            "(OLD.status <> 'draft' AND (NEW.definition IS NOT OLD.definition"
            " OR NEW.config_hash IS NOT OLD.config_hash"
            " OR NEW.version_number IS NOT OLD.version_number"
            " OR NEW.definition_id IS NOT OLD.definition_id))"
            " OR (NEW.status IS NOT OLD.status AND NOT ("
            "(OLD.status = 'draft' AND NEW.status = 'active')"
            " OR (OLD.status = 'active' AND NEW.status = 'retired')))",
        ),
    ]


def create_schema(engine: Engine) -> None:
    """Create all tables, partial indexes and guard triggers (idempotent)."""
    import intakeflow.models  # noqa: F401  (register every table)
    from intakeflow.core.db import Base

    _copy_partial_index_predicates(Base.metadata.tables.values())
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for stmt in _triggers(dict(Base.metadata.tables)):
            conn.execute(text(stmt))
