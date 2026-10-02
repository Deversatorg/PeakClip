"""plans and quota

Тарифы (этап 5) и одна запись расхода на прогон.

Цифры тарифов — из раздела 5.4 плана развёртывания. Они живут в таблице, чтобы
менять их командой (`cli.py plan-set`), а не выкатом; здесь — только стартовые
значения.

Revision ID: 5c1e0a7d2b94
Revises: 82a14d69c363
Create Date: 2026-09-19 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '5c1e0a7d2b94'
down_revision: Union[str, Sequence[str], None] = '82a14d69c363'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PLANS = [
    {"id": "free", "title": "Бесплатный", "monthly_minutes": 300, "max_vod_minutes": 180,
     "max_clips": 5, "max_height": 720, "retention_days": 7},
    {"id": "pro", "title": "Платный", "monthly_minutes": 3000, "max_vod_minutes": 720,
     "max_clips": 20, "max_height": 1080, "retention_days": 30},
]


def upgrade() -> None:
    """Upgrade schema."""
    plans = op.create_table(
        'plans',
        sa.Column('id', sa.String(length=16), nullable=False),
        sa.Column('title', sa.String(length=64), nullable=False),
        sa.Column('monthly_minutes', sa.Integer(), nullable=False),
        sa.Column('max_vod_minutes', sa.Integer(), nullable=False),
        sa.Column('max_clips', sa.Integer(), nullable=False),
        sa.Column('max_height', sa.Integer(), nullable=False),
        sa.Column('retention_days', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_plans')),
    )
    op.bulk_insert(plans, PLANS)

    # Тариф, которого нет в таблице, у существующих аккаунтов быть не может:
    # до этой миграции поле заполнялось только значением по умолчанию «free».
    # Но если кто-то правил базу руками — такой аккаунт тихо переводится на
    # бесплатный, а не роняет миграцию.
    op.execute("UPDATE users SET plan = 'free' WHERE plan NOT IN ('free', 'pro')")
    op.create_foreign_key(op.f('fk_users_plan_plans'), 'users', 'plans', ['plan'], ['id'])

    op.drop_index(op.f('ix_usage_events_job_id'), table_name='usage_events')
    op.create_index('uq_usage_events_job_id', 'usage_events', ['job_id'], unique=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_usage_events_job_id', table_name='usage_events')
    op.create_index(op.f('ix_usage_events_job_id'), 'usage_events', ['job_id'], unique=False)
    op.drop_constraint(op.f('fk_users_plan_plans'), 'users', type_='foreignkey')
    op.drop_table('plans')
