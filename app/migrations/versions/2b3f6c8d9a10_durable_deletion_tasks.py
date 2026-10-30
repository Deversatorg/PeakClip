"""Keep retryable cleanup intents for explicit clip and run deletion.

Revision ID: 2b3f6c8d9a10
Revises: d6f7b82c1a43
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "2b3f6c8d9a10"
down_revision = "d6f7b82c1a43"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deletion_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_deletion_tasks_created_at", "deletion_tasks", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_deletion_tasks_created_at", table_name="deletion_tasks")
    op.drop_table("deletion_tasks")
