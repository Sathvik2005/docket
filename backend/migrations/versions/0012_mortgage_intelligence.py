"""mortgage intelligence: entities, append-only events, bitemporal facts

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-06 18:00:00+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("now()")
_JSONB = postgresql.JSONB(astext_type=sa.Text())

GUARD_SQL = """
CREATE FUNCTION mortgage_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER event_evidence_guard BEFORE UPDATE OR DELETE ON event_evidence
  FOR EACH ROW EXECUTE FUNCTION mortgage_append_only();
CREATE TRIGGER temporal_facts_guard BEFORE UPDATE OR DELETE ON temporal_facts
  FOR EACH ROW EXECUTE FUNCTION mortgage_append_only();
CREATE TRIGGER fact_corrections_guard BEFORE UPDATE OR DELETE ON fact_corrections
  FOR EACH ROW EXECUTE FUNCTION mortgage_append_only();

CREATE FUNCTION mortgage_events_guard() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'UPDATE'
     AND (to_jsonb(NEW) - 'verification_status' - 'verified_by' - 'verified_at')
         = (to_jsonb(OLD) - 'verification_status' - 'verified_by' - 'verified_at') THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'mortgage_events is append-only (only verification may change)';
END $$ LANGUAGE plpgsql;
CREATE TRIGGER mortgage_events_guard BEFORE UPDATE OR DELETE ON mortgage_events
  FOR EACH ROW EXECUTE FUNCTION mortgage_events_guard();
"""

DROP_GUARD_SQL = """
DROP TRIGGER IF EXISTS mortgage_events_guard ON mortgage_events;
DROP FUNCTION IF EXISTS mortgage_events_guard();
DROP TRIGGER IF EXISTS fact_corrections_guard ON fact_corrections;
DROP TRIGGER IF EXISTS temporal_facts_guard ON temporal_facts;
DROP TRIGGER IF EXISTS event_evidence_guard ON event_evidence;
DROP FUNCTION IF EXISTS mortgage_append_only();
"""


def _created() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False)


def _tenant() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "entities",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("entity_type", sa.String(24), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        _created(),
    )
    op.create_table(
        "entity_identifiers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("entity_id", sa.Uuid(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("scheme", sa.String(32), nullable=False),
        sa.Column("value_hash", sa.String(64), nullable=False),
        _created(),
        sa.UniqueConstraint("tenant_id", "scheme", "value_hash"),
    )
    op.create_index("ix_entity_identifiers_entity_id", "entity_identifiers", ["entity_id"])
    op.create_table(
        "entity_relationships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("from_entity_id", sa.Uuid(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("to_entity_id", sa.Uuid(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("relationship_type", sa.String(48), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_entity_relationships_from_entity_id", "entity_relationships", ["from_entity_id"]
    )
    op.create_index(
        "ix_entity_relationships_to_entity_id", "entity_relationships", ["to_entity_id"]
    )
    op.add_column(
        "loan_participants",
        sa.Column("entity_id", sa.Uuid(), sa.ForeignKey("entities.id"), nullable=True),
    )
    op.create_table(
        "mortgage_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("mortgage_cases.id"), nullable=False),
        sa.Column("entity_id", sa.Uuid(), sa.ForeignKey("entities.id"), nullable=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("valid_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_document_id", sa.Uuid(), sa.ForeignKey("documents.id"), nullable=True),
        sa.Column("actor_type", sa.String(16), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("uncertainty", _JSONB, nullable=False),
        sa.Column("payload", _JSONB, nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column(
            "supersedes_event_id", sa.Uuid(), sa.ForeignKey("mortgage_events.id"), nullable=True
        ),
        sa.Column("verification_status", sa.String(16), nullable=False),
        sa.Column("verified_by", sa.String(64), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("chain_seq", sa.Integer(), nullable=False),
        sa.Column("prev_hash", sa.String(64), nullable=False),
        sa.Column("event_hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("tenant_id", "chain_seq"),
    )
    op.create_index("ix_mortgage_events_case_valid", "mortgage_events", ["case_id", "valid_time"])
    op.create_table(
        "event_evidence",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("mortgage_events.id"), nullable=False),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("region", _JSONB, nullable=True),
    )
    op.create_index("ix_event_evidence_event_id", "event_evidence", ["event_id"])
    op.create_table(
        "temporal_facts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("entity_id", sa.Uuid(), sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("mortgage_cases.id"), nullable=True),
        sa.Column("fact_type", sa.String(64), nullable=False),
        sa.Column("value", _JSONB, nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_event_id", sa.Uuid(), sa.ForeignKey("mortgage_events.id"), nullable=True),
        sa.Column("actor_id", sa.String(64), nullable=True),
    )
    op.create_index("ix_temporal_facts_entity_type", "temporal_facts", ["entity_id", "fact_type"])
    op.create_table(
        "fact_corrections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("fact_id", sa.Uuid(), sa.ForeignKey("temporal_facts.id"), nullable=False),
        sa.Column("replacement_id", sa.Uuid(), sa.ForeignKey("temporal_facts.id"), nullable=True),
        sa.Column("reason", sa.String(300), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=True),
        sa.UniqueConstraint("fact_id"),
    )
    op.execute(GUARD_SQL)


def downgrade() -> None:
    op.execute(DROP_GUARD_SQL)
    op.drop_table("fact_corrections")
    op.drop_table("temporal_facts")
    op.drop_table("event_evidence")
    op.drop_table("mortgage_events")
    op.drop_column("loan_participants", "entity_id")
    op.drop_table("entity_relationships")
    op.drop_table("entity_identifiers")
    op.drop_table("entities")
