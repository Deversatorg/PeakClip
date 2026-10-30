"""Persist a job's launch idempotency key in the job transaction."""

from alembic import op
import sqlalchemy as sa


revision = "83b6a12c09de"
down_revision = "2b3f6c8d9a10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("idempotency_key_hash", sa.String(length=64), nullable=True))
    op.add_column("jobs", sa.Column("idempotency_request_hash", sa.String(length=64), nullable=True))
    op.add_column("jobs", sa.Column("idempotency_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "uq_jobs_user_idempotency_key", "jobs", ["user_id", "idempotency_key_hash"],
        unique=True, postgresql_where=sa.text("idempotency_key_hash IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_jobs_user_idempotency_key", table_name="jobs")
    op.drop_column("jobs", "idempotency_expires_at")
    op.drop_column("jobs", "idempotency_request_hash")
    op.drop_column("jobs", "idempotency_key_hash")
