"""Remember whether a session cookie should persist across browser restarts."""
from alembic import op
import sqlalchemy as sa

revision = "c81a7f30d62e"
down_revision = "b7e80c91a2d4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column("remember_me", sa.Boolean(), server_default=sa.true(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("sessions", "remember_me")
