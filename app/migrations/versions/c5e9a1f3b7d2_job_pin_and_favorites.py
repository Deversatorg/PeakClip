"""job pin and favorite clips

Revision ID: c5e9a1f3b7d2
Revises: b4d2e8f61c07
Create Date: 2026-10-05

История в профиле (план 2026-10-05): закрепление нарезки и избранные клипы.

  pinned_at       — когда нарезку закрепили; NULL — не закреплена. Время, а не
                    флаг: закреплённые стоят наверху в порядке закрепления.
  favorite_clips  — ключи избранных клипов прогона (jobs/clip_files.clip_key).

Отдельными колонками, а не внутри `result`: его целиком переписывают нарезка,
дорезка и перерисовка, и отметка человека пропала бы при первой правке клипа.

Совместима со старым кодом (6.5): одна колонка необязательная, у другой
умолчание на стороне базы.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c5e9a1f3b7d2'
down_revision: Union[str, Sequence[str], None] = 'b4d2e8f61c07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('jobs', sa.Column('pinned_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('jobs', sa.Column('favorite_clips', postgresql.JSONB(astext_type=sa.Text()),
                                    server_default=sa.text("'[]'::jsonb"), nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('jobs', 'favorite_clips')
    op.drop_column('jobs', 'pinned_at')
