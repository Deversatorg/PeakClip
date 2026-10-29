"""Record the version of the legal terms accepted by each account."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7d8e4c2f109"
down_revision: Union[str, Sequence[str], None] = "f2a8d41c6b90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("accepted_terms_version", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "accepted_terms_version")
