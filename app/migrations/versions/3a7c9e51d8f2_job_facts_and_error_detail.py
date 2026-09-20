"""job facts and split error

Revision ID: 3a7c9e51d8f2
Revises: 9d3f6b1a4c27
Create Date: 2026-09-20

Наблюдаемость прогона (этап 7 плана развёртывания).

Три колонки, все добавляются и все с умолчанием — миграция совместима со
старым кодом, как требует 6.5: сначала колонки, потом выкат кода, который их
пишет. Между этими двумя шагами сервис работает.

  facts        — чем прогон обходился: кодировщик, распознавание речи,
                 причина деградации. Ради метрики «доля прогонов, кодировавших
                 на процессоре» (7.5): без видеокарты сервис не падает, а
                 молча работает втрое медленнее.
  error_kind   — класс исключения, по нему падения группируются в метриках.
  error_detail — полный стек. Человеку он не показывается никогда: в `error`
                 остаётся короткая причина без путей сервера.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '3a7c9e51d8f2'
down_revision: Union[str, Sequence[str], None] = '9d3f6b1a4c27'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('jobs', sa.Column('facts', postgresql.JSONB(astext_type=sa.Text()),
                                    nullable=True))
    op.add_column('jobs', sa.Column('error_kind', sa.String(length=64),
                                    server_default='', nullable=False))
    op.add_column('jobs', sa.Column('error_detail', sa.Text(),
                                    server_default='', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('jobs', 'error_detail')
    op.drop_column('jobs', 'error_kind')
    op.drop_column('jobs', 'facts')
