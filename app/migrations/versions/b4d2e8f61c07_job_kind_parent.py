"""job kind and parent

Revision ID: b4d2e8f61c07
Revises: e71f83a21b40
Create Date: 2026-10-04

Управление клипами прогона (план 2026-10-04, этап 3): дорезка и замена клипов
— это отдельная задача в той же очереди, привязанная к прогону, из которого
она берёт моменты и куда кладёт клипы.

  kind       — 'run' (прогон) или 'extend' (дорезка). Умолчание на стороне
               базы: строки, которые уже лежат в таблице, — прогоны, и старый
               код, не знающий о колонке, продолжает писать прогоны.
  parent_id  — прогон, к которому относится дорезка. Удаление прогона
               удаляет и его дорезки: без прогона им некуда класть клипы.

Совместима со старым кодом (6.5): обе колонки с умолчанием или
необязательные. Уникальный индекс «один активный на человека» не меняется
намеренно — он же не даст дорезке наложиться на новый прогон.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'b4d2e8f61c07'
down_revision: Union[str, Sequence[str], None] = 'e71f83a21b40'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('jobs', sa.Column('kind', sa.String(length=16),
                                    server_default='run', nullable=False))
    op.add_column('jobs', sa.Column('parent_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(op.f('fk_jobs_parent_id_jobs'), 'jobs', 'jobs', ['parent_id'], ['id'],
                          ondelete='CASCADE')
    op.create_index(op.f('ix_jobs_parent_id'), 'jobs', ['parent_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_jobs_parent_id'), table_name='jobs')
    op.drop_constraint(op.f('fk_jobs_parent_id_jobs'), 'jobs', type_='foreignkey')
    op.drop_column('jobs', 'parent_id')
    op.drop_column('jobs', 'kind')
