"""Persist queued clip renders and their idempotency keys."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "b7e80c91a2d4"
down_revision = "a46b2d9c7e31"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "render_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("args", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'pending'"),
                  nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("key_hash", sa.String(length=64), nullable=True),
        sa.Column("request_hash", sa.String(length=64), nullable=True),
        sa.Column("key_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("uq_render_requests_user_key", "render_requests",
                    ["user_id", "key_hash"], unique=True,
                    postgresql_where=sa.text("key_hash IS NOT NULL"))
    op.create_index("ix_render_requests_user_status", "render_requests",
                    ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_render_requests_user_status", table_name="render_requests")
    op.drop_index("uq_render_requests_user_key", table_name="render_requests")
    op.drop_table("render_requests")
