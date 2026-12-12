"""simulated partner: claims, idempotency records, scenarios, request log

Revision ID: b001
Revises: 0003
Create Date: 2026-10-26

Track B migration, re-chained after 0003 on merge.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b001"
down_revision = "0003"
branch_labels = None
depends_on = None


def _now() -> sa.sql.elements.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "sim_claims",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("claim_number", sa.String(32), nullable=False, unique=True),
        sa.Column("external_document_id", sa.String(128), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("correlation_id", sa.String(64), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
    )
    op.create_index("ix_sim_claims_external_document_id", "sim_claims", ["external_document_id"])
    op.create_table(
        "sim_idempotency_records",
        sa.Column("idempotency_key", sa.String(128), primary_key=True),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column("response_body", postgresql.JSONB(), nullable=False),
        sa.Column("claim_id", sa.Uuid(), sa.ForeignKey("sim_claims.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
    )
    op.create_table(
        "sim_scenarios",
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("config", postgresql.JSONB(), nullable=False),
        sa.Column("remaining_failures", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
    )
    op.create_table(
        "sim_request_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=True),
        sa.Column("request_sha256", sa.String(64), nullable=True),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("scenario_mode", sa.String(32), nullable=True),
        sa.Column("claim_number", sa.String(32), nullable=True),
        sa.Column("correlation_id", sa.String(64), nullable=True),
    )
    op.create_index("ix_sim_request_log_idempotency_key", "sim_request_log", ["idempotency_key"])


def downgrade() -> None:
    op.drop_index("ix_sim_request_log_idempotency_key", table_name="sim_request_log")
    op.drop_table("sim_request_log")
    op.drop_table("sim_scenarios")
    op.drop_table("sim_idempotency_records")
    op.drop_index("ix_sim_claims_external_document_id", table_name="sim_claims")
    op.drop_table("sim_claims")
