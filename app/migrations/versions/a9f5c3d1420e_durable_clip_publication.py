"""Persist clip publication after the GPU renderer releases its slot.

Revision ID: a9f5c3d1420e
Revises: 4e0d1a9b7c62
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a9f5c3d1420e"
down_revision = "4e0d1a9b7c62"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("render_finished_at", sa.DateTime(timezone=True)))
    op.add_column("jobs", sa.Column("render_seconds", sa.Float()))
    op.add_column("jobs", sa.Column("publication_data", postgresql.JSONB()))
    op.drop_index("uq_jobs_one_active_per_user", table_name="jobs")
    op.create_index("uq_jobs_one_active_per_user", "jobs", ["user_id"], unique=True,
                    postgresql_where=sa.text("status IN ('queued', 'running', 'publishing')"))

    op.create_table(
        "publication_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("source_name", sa.Text(), nullable=False),
        sa.Column("uid", sa.String(32)),
        sa.Column("record", postgresql.JSONB(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("files", postgresql.JSONB()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("claim_token", postgresql.UUID(as_uuid=True)),
        sa.Column("claim_until", sa.DateTime(timezone=True)),
        sa.Column("error_kind", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("job_id", "kind", "ordinal",
                            name="uq_publication_items_job_kind_ordinal"),
        sa.UniqueConstraint("job_id", "kind", "source_name",
                            name="uq_publication_items_job_kind_source"),
    )
    op.create_index("ix_publication_items_due", "publication_items",
                    ["state", "next_attempt_at", "claim_until"])
    op.create_index("ix_publication_items_job_state", "publication_items",
                    ["job_id", "state"])


def downgrade() -> None:
    op.drop_index("ix_publication_items_job_state", table_name="publication_items")
    op.drop_index("ix_publication_items_due", table_name="publication_items")
    op.drop_table("publication_items")
    op.drop_index("uq_jobs_one_active_per_user", table_name="jobs")
    op.create_index("uq_jobs_one_active_per_user", "jobs", ["user_id"], unique=True,
                    postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.drop_column("jobs", "publication_data")
    op.drop_column("jobs", "render_seconds")
    op.drop_column("jobs", "render_finished_at")
