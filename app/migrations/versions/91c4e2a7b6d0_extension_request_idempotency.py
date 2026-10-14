"""Persist idempotency receipts for clip extension operations."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "91c4e2a7b6d0"
down_revision = "c81a7f30d62e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "extension_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("extension_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False, server_default="202"),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("key_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["extension_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_extension_requests_user_key", "extension_requests",
                    ["user_id", "key_hash"], unique=True)
    op.create_index("ix_extension_requests_expiry", "extension_requests", ["key_expires_at"])


def downgrade() -> None:
    op.drop_index("ix_extension_requests_expiry", table_name="extension_requests")
    op.drop_index("uq_extension_requests_user_key", table_name="extension_requests")
    op.drop_table("extension_requests")
