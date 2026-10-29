"""Track planned object uploads for durable quota accounting."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "f6a29c81d043"
down_revision = "91c4e2a7b6d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "upload_intents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bucket", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index("ix_upload_intents_batch_id", "upload_intents", ["batch_id"])
    op.create_index("ix_upload_intents_user_id", "upload_intents", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_upload_intents_user_id", table_name="upload_intents")
    op.drop_index("ix_upload_intents_batch_id", table_name="upload_intents")
    op.drop_table("upload_intents")
