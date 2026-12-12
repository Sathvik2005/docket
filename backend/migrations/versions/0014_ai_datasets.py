"""AI datasets: immutable dataset versions and examples from governed review feedback

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-06 20:00:00+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("now()")
_JSONB = postgresql.JSONB(astext_type=sa.Text())

GUARD_SQL = """
CREATE FUNCTION ai_datasets_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION '% is append-only (dataset versions are immutable)', TG_TABLE_NAME;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER ai_dataset_versions_guard BEFORE UPDATE OR DELETE ON ai_dataset_versions
  FOR EACH ROW EXECUTE FUNCTION ai_datasets_append_only();
CREATE TRIGGER ai_dataset_examples_guard BEFORE UPDATE OR DELETE ON ai_dataset_examples
  FOR EACH ROW EXECUTE FUNCTION ai_datasets_append_only();
"""

DROP_GUARD_SQL = """
DROP TRIGGER IF EXISTS ai_dataset_examples_guard ON ai_dataset_examples;
DROP TRIGGER IF EXISTS ai_dataset_versions_guard ON ai_dataset_versions;
DROP FUNCTION IF EXISTS ai_datasets_append_only();
"""


def _fk(col: str, target: str, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(col, sa.Uuid(), sa.ForeignKey(target), nullable=nullable)


def _tenant() -> sa.Column:  # type: ignore[type-arg]
    return _fk("tenant_id", "tenants.id")


def _created() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False)


def upgrade() -> None:
    op.create_table(
        "ai_datasets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(300), nullable=False),
        _fk("created_by", "users.id", True),
        _created(),
        sa.UniqueConstraint("tenant_id", "name"),
    )
    op.create_table(
        "ai_dataset_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        _fk("dataset_id", "ai_datasets.id"),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("params", _JSONB, nullable=False),
        sa.Column("manifest_hash", sa.String(64), nullable=False),
        sa.Column("report", _JSONB, nullable=False),
        _fk("created_by", "users.id", True),
        _created(),
        sa.UniqueConstraint("dataset_id", "version_number"),
    )
    op.create_index("ix_ai_dataset_versions_dataset_id", "ai_dataset_versions", ["dataset_id"])
    op.create_table(
        "ai_dataset_examples",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        _fk("dataset_version_id", "ai_dataset_versions.id"),
        _fk("field_id", "extracted_fields.id"),
        _fk("correction_id", "field_corrections.id"),
        _fk("task_id", "review_tasks.id"),
        _fk("decision_id", "review_decisions.id"),
        sa.Column("label_kind", sa.String(12), nullable=False),
        sa.Column("split", sa.String(8), nullable=False),
        _fk("case_id", "mortgage_cases.id", True),
        sa.Column("program_code", sa.String(32), nullable=False),
        sa.Column("document_type", sa.String(64), nullable=False),
        sa.Column("field_name", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("provenance", _JSONB, nullable=False),
        sa.UniqueConstraint("dataset_version_id", "field_id"),
    )
    op.create_index(
        "ix_ai_dataset_examples_dataset_version_id", "ai_dataset_examples", ["dataset_version_id"]
    )
    op.execute(GUARD_SQL)


def downgrade() -> None:
    op.execute(DROP_GUARD_SQL)
    op.drop_table("ai_dataset_examples")
    op.drop_table("ai_dataset_versions")
    op.drop_table("ai_datasets")
