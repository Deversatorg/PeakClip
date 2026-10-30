"""Conservative free-plan defaults for the invited pilot.

Revision ID: c0e2a6105b47
Revises: e71f83a21b40
Create Date: 2026-10-02

Only the untouched pre-pilot defaults change. Operators can still configure
different limits with cli.py plan-set without a later migration overwriting them.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "c0e2a6105b47"
down_revision: Union[str, Sequence[str], None] = "e71f83a21b40"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        UPDATE plans
        SET monthly_minutes = 120, max_vod_minutes = 60,
            max_clips = 3, max_height = 720
        WHERE id = 'free' AND monthly_minutes = 300
          AND max_vod_minutes = 180 AND max_clips = 5
          AND max_height = 1080 AND retention_days = 7
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE plans
        SET monthly_minutes = 300, max_vod_minutes = 180,
            max_clips = 5, max_height = 1080
        WHERE id = 'free' AND monthly_minutes = 120
          AND max_vod_minutes = 60 AND max_clips = 3
          AND max_height = 720 AND retention_days = 7
    """)
