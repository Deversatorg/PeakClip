"""Render jobs that currently hold a run against retention cleanup."""
import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import UUID_PK, now_column


class RunEditClaim(Base):
    __tablename__ = "run_edit_claims"

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    render_id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="render",
                                      server_default=text("'render'"))
    created_at: Mapped[datetime] = now_column()

    __table_args__ = (Index("ix_run_edit_claims_render_id", "render_id"),)
