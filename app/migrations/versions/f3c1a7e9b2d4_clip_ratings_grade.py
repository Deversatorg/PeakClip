"""clip ratings grade 0-3

Revision ID: f3c1a7e9b2d4
Revises: b7e2c4f19a85
Create Date: 2026-10-18

Оценка беты — шкала 0–3 вместо слов «беру / так себе / мимо»: 0 — сломанный
клип (нет звука, плохая картинка), 1 — слабый, 2 — хороший, 3 — очень
сильный (models/clip_feedback.py). Слова не отличали сломанный файл от
слабого момента, а в обучение это идёт по-разному: сломанный — никак.

Колонка verdict заменяется на grade. Уже стоящие оценки переносятся так:
«беру» → 2, «так себе» → 1, «мимо» → 1 — «мимо» значило «нечего
публиковать», а не «файл сломан», и ближе всего к нему «слабый». Обратный
шаг сводит цифры к словам: 2 и 3 → «беру», 1 → «так себе», 0 → «мимо».
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f3c1a7e9b2d4'
down_revision: Union[str, Sequence[str], None] = 'b7e2c4f19a85'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('clip_ratings', sa.Column('grade', sa.SmallInteger(), nullable=True))
    op.execute("UPDATE clip_ratings SET grade = CASE verdict WHEN 'take' THEN 2 ELSE 1 END")
    op.alter_column('clip_ratings', 'grade', nullable=False)
    op.drop_constraint(op.f('ck_clip_ratings_verdict'), 'clip_ratings', type_='check')
    op.drop_column('clip_ratings', 'verdict')
    op.create_check_constraint(op.f('ck_clip_ratings_grade'), 'clip_ratings',
                               'grade BETWEEN 0 AND 3')


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column('clip_ratings', sa.Column('verdict', sa.String(length=8), nullable=True))
    op.execute("UPDATE clip_ratings SET verdict = CASE WHEN grade >= 2 THEN 'take' "
               "WHEN grade = 1 THEN 'meh' ELSE 'miss' END")
    op.alter_column('clip_ratings', 'verdict', nullable=False)
    op.drop_constraint(op.f('ck_clip_ratings_grade'), 'clip_ratings', type_='check')
    op.drop_column('clip_ratings', 'grade')
    op.create_check_constraint(op.f('ck_clip_ratings_verdict'), 'clip_ratings',
                               "verdict IN ('take', 'meh', 'miss')")
