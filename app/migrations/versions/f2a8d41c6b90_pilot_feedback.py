"""Store private feedback for finished pilot runs."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f2a8d41c6b90"
down_revision: Union[str, Sequence[str], None] = "c0e2a6105b47"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pilot_feedback",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=True),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5",
                           name="ck_pilot_feedback_rating"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", name="uq_pilot_feedback_job"),
    )
    op.create_index("ix_pilot_feedback_user", "pilot_feedback", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_pilot_feedback_user", table_name="pilot_feedback")
    op.drop_table("pilot_feedback")
