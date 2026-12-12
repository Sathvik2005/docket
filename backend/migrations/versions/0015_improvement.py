"""improvement governance: proposals, replay jobs/results, release records

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-06 21:00:00+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("now()")
_JSONB = postgresql.JSONB(astext_type=sa.Text())

GUARD_SQL = """
CREATE FUNCTION improvement_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER replay_case_results_guard BEFORE UPDATE OR DELETE ON replay_case_results
  FOR EACH ROW EXECUTE FUNCTION improvement_append_only();
CREATE TRIGGER release_records_guard BEFORE UPDATE OR DELETE ON release_records
  FOR EACH ROW EXECUTE FUNCTION improvement_append_only();
"""

DROP_GUARD_SQL = """
DROP TRIGGER IF EXISTS release_records_guard ON release_records;
DROP TRIGGER IF EXISTS replay_case_results_guard ON replay_case_results;
DROP FUNCTION IF EXISTS improvement_append_only();
"""


def _fk(col: str, target: str, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(col, sa.Uuid(), sa.ForeignKey(target), nullable=nullable)


def _ts(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), server_default=_NOW, nullable=False)


def upgrade() -> None:
    op.create_table(
        "improvement_proposals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _fk("tenant_id", "tenants.id"),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("rationale", sa.String(1000), nullable=False),
        _fk("baseline_rule_version_id", "rule_versions.id", True),
        _fk("candidate_rule_version_id", "rule_versions.id"),
        sa.Column("status", sa.String(16), nullable=False),
        _fk("created_by", "users.id", True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_table(
        "replay_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _fk("tenant_id", "tenants.id"),
        _fk("proposal_id", "improvement_proposals.id"),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("selection", _JSONB, nullable=False),
        sa.Column("summary", _JSONB, nullable=False),
        _fk("created_by", "users.id", True),
        _ts("created_at"),
    )
    op.create_index("ix_replay_jobs_proposal_id", "replay_jobs", ["proposal_id"])
    op.create_table(
        "replay_case_results",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _fk("tenant_id", "tenants.id"),
        _fk("job_id", "replay_jobs.id"),
        _fk("case_id", "mortgage_cases.id"),
        sa.Column("baseline_matched", sa.Boolean(), nullable=True),
        sa.Column("candidate_matched", sa.Boolean(), nullable=False),
        sa.Column("baseline_actions", _JSONB, nullable=False),
        sa.Column("candidate_actions", _JSONB, nullable=False),
        sa.Column("changed", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_replay_case_results_job_id", "replay_case_results", ["job_id"])
    op.create_table(
        "release_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _fk("tenant_id", "tenants.id"),
        _fk("proposal_id", "improvement_proposals.id"),
        sa.Column("kind", sa.String(12), nullable=False),
        _fk("from_rule_version_id", "rule_versions.id", True),
        _fk("to_rule_version_id", "rule_versions.id"),
        _fk("replay_job_id", "replay_jobs.id", True),
        _fk("approved_by", "users.id"),
        sa.Column("note", sa.String(500), nullable=False),
        _ts("created_at"),
    )
    op.create_index("ix_release_records_proposal_id", "release_records", ["proposal_id"])
    op.execute(GUARD_SQL)


def downgrade() -> None:
    op.execute(DROP_GUARD_SQL)
    op.drop_table("release_records")
    op.drop_table("replay_case_results")
    op.drop_table("replay_jobs")
    op.drop_table("improvement_proposals")
