"""Keep upload reservations tied to their object-storage destination."""
from alembic import op
import sqlalchemy as sa


revision = "27d49e8b0f6a"
down_revision = "f6a29c81d043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing S3 reservations cannot be assigned a trustworthy endpoint from
    # the database alone. NULL makes recovery retain them for manual review.
    op.add_column("upload_intents", sa.Column("target_id", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("upload_intents", "target_id")
