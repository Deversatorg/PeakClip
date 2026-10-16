"""clip ratings and events

Revision ID: d41f7a2c9e63
Revises: c5e9a1f3b7d2
Create Date: 2026-10-16

Закрытая бета (2026-10-16): оценка клипа человеком и неявные сигналы.

  clip_ratings — «беру / так себе / мимо», причины и заметка; одна оценка
                 у человека на клип (uq_clip_ratings_user_clip).
  clip_events  — скачал или удалил клип: кто, что и когда. Только дописывается.

job_id у обеих — без внешнего ключа намеренно: удалённая из истории нарезка
не должна уносить с собой разметку беты (см. models/clip_feedback.py).

Совместима со старым кодом (6.5): только новые таблицы, существующие не
трогаются.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd41f7a2c9e63'
down_revision: Union[str, Sequence[str], None] = 'c5e9a1f3b7d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('clip_ratings',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('job_id', sa.UUID(), nullable=False),
    sa.Column('clip_key', sa.Text(), nullable=False),
    sa.Column('candidate_id', sa.String(length=64), nullable=False),
    sa.Column('version_id', sa.String(length=64), nullable=False),
    sa.Column('verdict', sa.String(length=8), nullable=False),
    sa.Column('reasons', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('note', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("verdict IN ('take', 'meh', 'miss')", name=op.f('ck_clip_ratings_verdict')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_clip_ratings_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_clip_ratings')),
    sa.UniqueConstraint('user_id', 'job_id', 'clip_key', name='uq_clip_ratings_user_clip')
    )
    op.create_index('ix_clip_ratings_job_id', 'clip_ratings', ['job_id'], unique=False)
    op.create_table('clip_events',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('job_id', sa.UUID(), nullable=False),
    sa.Column('clip_key', sa.Text(), nullable=False),
    sa.Column('candidate_id', sa.String(length=64), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('meta', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('download', 'delete')", name=op.f('ck_clip_events_kind')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_clip_events_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_clip_events'))
    )
    op.create_index('ix_clip_events_job_id', 'clip_events', ['job_id'], unique=False)
    op.create_index('ix_clip_events_user_created', 'clip_events', ['user_id', 'created_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_clip_events_user_created', table_name='clip_events')
    op.drop_index('ix_clip_events_job_id', table_name='clip_events')
    op.drop_table('clip_events')
    op.drop_index('ix_clip_ratings_job_id', table_name='clip_ratings')
    op.drop_table('clip_ratings')
