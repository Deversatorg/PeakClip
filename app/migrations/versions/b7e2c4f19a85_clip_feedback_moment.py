"""clip feedback moment snapshot

Revision ID: b7e2c4f19a85
Revises: d41f7a2c9e63
Create Date: 2026-10-18

Оценки и сигналы беты несут снимок момента (`moment`): признаки кандидата,
параметры прогона, версия клипа и место в выдаче на минуту действия
(jobs/clip_feedback.snapshot). С ним строка — готовая запись датасета для
обучения ранжировщика, и признаки не надо потом искать в базе воркера.

Совместима со старым кодом (6.5): только новые колонки, необязательные; у
строк, записанных до неё, снимка нет, и выгрузка их честно считает.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'b7e2c4f19a85'
down_revision: Union[str, Sequence[str], None] = 'd41f7a2c9e63'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('clip_ratings', sa.Column(
        'moment', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column('clip_events', sa.Column(
        'moment', postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('clip_events', 'moment')
    op.drop_column('clip_ratings', 'moment')
