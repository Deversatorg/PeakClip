"""Live recording, confirmed moments and host-local scratch space allocations."""
import uuid
from datetime import datetime

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Float, ForeignKey,
                        Index, Integer, String, UniqueConstraint, text)
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import UUID_PK, now_column, ts_column, updated_column, uuid_pk


class StreamSession(Base):
    __tablename__ = "stream_sessions"

    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    host_id: Mapped[str] = mapped_column(String(64), nullable=False)
    stop_requested_at: Mapped[datetime | None] = ts_column()
    record_head_s: Mapped[float] = mapped_column(Float, nullable=False, server_default=text("0"))
    record_end_s: Mapped[float | None] = mapped_column(Float)
    owner_token: Mapped[uuid.UUID | None] = mapped_column(UUID_PK)
    lease_until: Mapped[datetime | None] = ts_column()
    heartbeat_at: Mapped[datetime | None] = ts_column()
    end_reason: Mapped[str | None] = mapped_column(String(64))
    last_claimed_at: Mapped[datetime | None] = ts_column()

    __table_args__ = (
        Index("ix_stream_sessions_host_claimed", "host_id", "last_claimed_at"),
        CheckConstraint("(owner_token IS NULL) = (lease_until IS NULL)", name="lease"),
        CheckConstraint("record_head_s >= 0 AND (record_end_s IS NULL OR "
                        "(stop_requested_at IS NOT NULL AND record_end_s = record_head_s))",
                        name="boundary"),
    )


class StreamMoment(Base):
    __tablename__ = "stream_moments"

    id: Mapped[uuid.UUID] = uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("stream_sessions.job_id", ondelete="CASCADE"), nullable=False)
    candidate_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_s: Mapped[float] = mapped_column(Float, nullable=False)
    clip_start_s: Mapped[float] = mapped_column(Float, nullable=False)
    clip_end_s: Mapped[float] = mapped_column(Float, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'detected'"))
    ready_at: Mapped[datetime | None] = ts_column()
    expires_at: Mapped[datetime] = ts_column(nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    claim_token: Mapped[uuid.UUID | None] = mapped_column(UUID_PK)
    claim_until: Mapped[datetime | None] = ts_column()
    abort: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    reason: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = now_column()
    updated_at: Mapped[datetime] = updated_column()

    __table_args__ = (
        UniqueConstraint("job_id", "candidate_id", name="uq_stream_moments_candidate"),
        Index("ix_stream_moments_job_status_ready", "job_id", "status", "ready_at"),
        CheckConstraint("status IN ('detected', 'ready', 'cutting', 'staged', 'published', "
                        "'skipped', 'failed')", name="status"),
        CheckConstraint("clip_start_s >= 0 AND clip_start_s <= event_s AND event_s < clip_end_s",
                        name="window"),
        CheckConstraint("attempts BETWEEN 0 AND 3", name="attempts"),
        CheckConstraint("(claim_token IS NULL) = (claim_until IS NULL) AND "
                        "(status = 'cutting') = (claim_token IS NOT NULL)", name="claim"),
    )


class StreamDiskReservation(Base):
    __tablename__ = "stream_disk_reservations"

    host_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    moment_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("stream_moments.id", ondelete="CASCADE"), nullable=False)
    claim_token: Mapped[uuid.UUID] = mapped_column(UUID_PK, nullable=False)
    reserved_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    lease_until: Mapped[datetime] = ts_column(nullable=False)

    __table_args__ = (
        CheckConstraint("reserved_bytes > 0", name="bytes"),
    )
