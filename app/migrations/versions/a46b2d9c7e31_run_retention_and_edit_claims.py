"""Track run retention claims and queued edits that hold runs."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "a46b2d9c7e31"
down_revision = "83b6a12c09de"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "jobs", sa.Column("retention_state", sa.String(length=16),
                           server_default=sa.text("'live'"), nullable=False))
    op.add_column(
        "jobs", sa.Column("retention_claim_token", postgresql.UUID(as_uuid=True),
                           nullable=True))
    op.add_column(
        "jobs", sa.Column("retention_claim_until", sa.DateTime(timezone=True),
                           nullable=True))
    # Earlier releases recorded successful expiry only in result JSON. Carry
    # that state forward so old runs remain eligible for 90-day history prune.
    op.execute("UPDATE jobs SET retention_state = 'expired' "
               "WHERE result->>'expired' = 'true'")
    op.create_table(
        "run_edit_claims",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("render_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=16), server_default=sa.text("'render'"),
                  nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id", "render_id"),
    )
    op.create_index("ix_run_edit_claims_render_id", "run_edit_claims", ["render_id"])


def downgrade() -> None:
    op.drop_index("ix_run_edit_claims_render_id", table_name="run_edit_claims")
    op.drop_table("run_edit_claims")
    op.drop_column("jobs", "retention_claim_until")
    op.drop_column("jobs", "retention_claim_token")
    op.drop_column("jobs", "retention_state")
