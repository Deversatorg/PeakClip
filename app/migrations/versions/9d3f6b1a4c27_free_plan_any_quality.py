"""free plan any quality

Бесплатный тариф получает любое качество видео, включая 1080p. Решение
временное («пока что», 2026-09-19): потолок качества остаётся в таблице, и
вернуть его — одна команда `cli.py plan-set free max_height 720`.

Миграцией, а не правкой базы руками: цифры тарифов живут в базе, и без этой
миграции рабочий сервис при первом развёртывании получил бы прежние 720p.

Revision ID: 9d3f6b1a4c27
Revises: 5c1e0a7d2b94
Create Date: 2026-09-19 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '9d3f6b1a4c27'
down_revision: Union[str, Sequence[str], None] = '5c1e0a7d2b94'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Только если потолок всё ещё стартовый: значение, выставленное
    # командой plan-set, миграция не перетирает.
    op.execute("UPDATE plans SET max_height = 1080 WHERE id = 'free' AND max_height = 720")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("UPDATE plans SET max_height = 720 WHERE id = 'free' AND max_height = 1080")
