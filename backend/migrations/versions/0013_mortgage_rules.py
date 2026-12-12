"""mortgage knowledge and rules: guidelines, rule versions, evaluations, workflow actions

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-06 19:00:00+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: str | Sequence[str] | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("now()")
_JSONB = postgresql.JSONB(astext_type=sa.Text())

GUARD_SQL = """
CREATE FUNCTION rules_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER rule_evaluations_guard BEFORE UPDATE OR DELETE ON rule_evaluations
  FOR EACH ROW EXECUTE FUNCTION rules_append_only();
CREATE TRIGGER workflow_outcomes_guard BEFORE UPDATE OR DELETE ON workflow_outcomes
  FOR EACH ROW EXECUTE FUNCTION rules_append_only();
CREATE TRIGGER rule_versions_no_delete BEFORE DELETE ON rule_versions
  FOR EACH ROW EXECUTE FUNCTION rules_append_only();

CREATE FUNCTION rule_versions_guard() RETURNS trigger AS $$
BEGIN
  IF OLD.status <> 'draft' AND (
       NEW.definition IS DISTINCT FROM OLD.definition
    OR NEW.config_hash IS DISTINCT FROM OLD.config_hash
    OR NEW.guideline_section_id IS DISTINCT FROM OLD.guideline_section_id
    OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
    OR NEW.effective_to IS DISTINCT FROM OLD.effective_to
    OR NEW.version_number IS DISTINCT FROM OLD.version_number
    OR NEW.rule_id IS DISTINCT FROM OLD.rule_id) THEN
    RAISE EXCEPTION 'rule version content is frozen once submitted';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER rule_versions_content_guard BEFORE UPDATE ON rule_versions
  FOR EACH ROW EXECUTE FUNCTION rule_versions_guard();
"""

DROP_GUARD_SQL = """
DROP TRIGGER IF EXISTS rule_versions_content_guard ON rule_versions;
DROP FUNCTION IF EXISTS rule_versions_guard();
DROP TRIGGER IF EXISTS rule_versions_no_delete ON rule_versions;
DROP TRIGGER IF EXISTS workflow_outcomes_guard ON workflow_outcomes;
DROP TRIGGER IF EXISTS rule_evaluations_guard ON rule_evaluations;
DROP FUNCTION IF EXISTS rules_append_only();
"""


def _id() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("id", sa.Uuid(), primary_key=True)


def _tenant() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False)


def _created() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False)


def _fk(col: str, target: str, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(col, sa.Uuid(), sa.ForeignKey(target), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "guideline_sources",
        _id(),
        _tenant(),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("authority", sa.String(120), nullable=False),
        _created(),
        sa.UniqueConstraint("tenant_id", "code"),
    )
    op.create_table(
        "guideline_versions",
        _id(),
        _tenant(),
        _fk("source_id", "guideline_sources.id"),
        sa.Column("label", sa.String(64), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        _fk("approved_by", "users.id", True),
        _fk("created_by", "users.id", True),
        _created(),
        sa.UniqueConstraint("source_id", "label"),
    )
    op.create_index("ix_guideline_versions_source_id", "guideline_versions", ["source_id"])
    op.create_table(
        "guideline_sections",
        _id(),
        _tenant(),
        _fk("version_id", "guideline_versions.id"),
        sa.Column("section_ref", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("summary", sa.String(600), nullable=False),
        sa.UniqueConstraint("version_id", "section_ref"),
    )
    op.create_index("ix_guideline_sections_version_id", "guideline_sections", ["version_id"])
    op.create_table(
        "rule_definitions",
        _id(),
        _tenant(),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        _created(),
        sa.UniqueConstraint("tenant_id", "code"),
    )
    op.create_table(
        "rule_versions",
        _id(),
        _tenant(),
        _fk("rule_id", "rule_definitions.id"),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("definition", _JSONB, nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        _fk("guideline_section_id", "guideline_sections.id", True),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        _fk("created_by", "users.id", True),
        _fk("approved_by", "users.id", True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        _created(),
        sa.UniqueConstraint("rule_id", "version_number"),
    )
    op.create_index("ix_rule_versions_rule_id", "rule_versions", ["rule_id"])
    op.create_table(
        "rule_applicability",
        _id(),
        _tenant(),
        _fk("rule_version_id", "rule_versions.id"),
        sa.Column("program_code", sa.String(32), nullable=True),
        sa.Column("product_code", sa.String(64), nullable=True),
        sa.Column("lifecycle_stage", sa.String(40), nullable=True),
        sa.Column("jurisdiction", sa.String(32), nullable=True),
    )
    op.create_index(
        "ix_rule_applicability_rule_version_id", "rule_applicability", ["rule_version_id"]
    )
    op.create_table(
        "rule_test_cases",
        _id(),
        _tenant(),
        _fk("rule_version_id", "rule_versions.id"),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("context", _JSONB, nullable=False),
        sa.Column("expect_match", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_rule_test_cases_rule_version_id", "rule_test_cases", ["rule_version_id"])
    op.create_table(
        "rule_evaluations",
        _id(),
        _tenant(),
        _fk("rule_version_id", "rule_versions.id"),
        _fk("case_id", "mortgage_cases.id"),
        _fk("trigger_event_id", "mortgage_events.id", True),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("context", _JSONB, nullable=False),
        sa.Column("matched", sa.Boolean(), nullable=False),
        sa.Column("trace", _JSONB, nullable=False),
        sa.Column("evaluated_by", sa.String(64), nullable=True),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rule_evaluations_case", "rule_evaluations", ["case_id", "evaluated_at"])
    op.create_table(
        "workflow_executions",
        _id(),
        _tenant(),
        _fk("evaluation_id", "rule_evaluations.id"),
        _fk("case_id", "mortgage_cases.id"),
        _fk("rule_version_id", "rule_versions.id"),
        sa.Column("action_type", sa.String(32), nullable=False),
        sa.Column("params", _JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        _created(),
    )
    op.create_index(
        "ix_workflow_executions_evaluation_id", "workflow_executions", ["evaluation_id"]
    )
    op.create_index("ix_workflow_executions_case_id", "workflow_executions", ["case_id"])
    op.create_table(
        "workflow_outcomes",
        _id(),
        _tenant(),
        sa.Column(
            "execution_id",
            sa.Uuid(),
            sa.ForeignKey("workflow_executions.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("note", sa.String(300), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute(GUARD_SQL)


def downgrade() -> None:
    op.execute(DROP_GUARD_SQL)
    for table in (
        "workflow_outcomes",
        "workflow_executions",
        "rule_evaluations",
        "rule_test_cases",
        "rule_applicability",
        "rule_versions",
        "rule_definitions",
        "guideline_sections",
        "guideline_versions",
        "guideline_sources",
    ):
        op.drop_table(table)
