"""Let later cleanup work run when an old storage operation keeps failing.

Revision ID: 4e0d1a9b7c62
Revises: 27d49e8b0f6a
"""
import sqlalchemy as sa
from alembic import op

revision = "4e0d1a9b7c62"
down_revision = "27d49e8b0f6a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("deletion_tasks", sa.Column(
        "last_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("upload_intents", sa.Column(
        "last_attempt_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("upload_intents", "last_attempt_at")
    op.drop_column("deletion_tasks", "last_attempt_at")
