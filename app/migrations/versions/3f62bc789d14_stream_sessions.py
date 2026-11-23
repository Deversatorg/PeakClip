"""Store live recording state, moment leases and durable publication identity."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "3f62bc789d14"
down_revision = "6d0c29aef41b"
branch_labels = None
depends_on = None


def upgrade():
    op.create_check_constraint("kind", "jobs", "kind IN ('run', 'extend', 'stream')")
    op.create_table(
        "stream_sessions",
        sa.Column("job_id", postgresql.UUID(), nullable=False),
        sa.Column("host_id", sa.String(64), nullable=False),
        sa.Column("stop_requested_at", sa.DateTime(timezone=True)),
        sa.Column("record_head_s", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column("record_end_s", sa.Float()),
        sa.Column("owner_token", postgresql.UUID()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("end_reason", sa.String(64)),
        sa.Column("last_claimed_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("job_id"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.CheckConstraint("(owner_token IS NULL) = (lease_until IS NULL)", name="lease"),
        sa.CheckConstraint("record_head_s >= 0 AND (record_end_s IS NULL OR "
                           "(stop_requested_at IS NOT NULL AND record_end_s = record_head_s))",
                           name="boundary"),
    )
    op.create_index("ix_stream_sessions_host_claimed", "stream_sessions",
                    ["host_id", "last_claimed_at"])
    op.create_table(
        "stream_moments",
        sa.Column("id", postgresql.UUID(), nullable=False),
        sa.Column("job_id", postgresql.UUID(), nullable=False),
        sa.Column("candidate_id", sa.String(128), nullable=False),
        sa.Column("event_s", sa.Float(), nullable=False),
        sa.Column("clip_start_s", sa.Float(), nullable=False),
        sa.Column("clip_end_s", sa.Float(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'detected'")),
        sa.Column("ready_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("claim_token", postgresql.UUID()),
        sa.Column("claim_until", sa.DateTime(timezone=True)),
        sa.Column("abort", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("reason", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["job_id"], ["stream_sessions.job_id"], ondelete="CASCADE"),
        sa.UniqueConstraint("job_id", "candidate_id", name="uq_stream_moments_candidate"),
        sa.CheckConstraint("status IN ('detected', 'ready', 'cutting', 'staged', 'published', "
                           "'skipped', 'failed')", name="status"),
        sa.CheckConstraint("clip_start_s >= 0 AND clip_start_s <= event_s AND event_s < clip_end_s",
                           name="window"),
        sa.CheckConstraint("attempts BETWEEN 0 AND 3", name="attempts"),
        sa.CheckConstraint("(claim_token IS NULL) = (claim_until IS NULL) AND "
                           "(status = 'cutting') = (claim_token IS NOT NULL)", name="claim"),
    )
    op.create_index("ix_stream_moments_job_status_ready", "stream_moments",
                    ["job_id", "status", "ready_at"])
    op.create_table(
        "stream_disk_reservations",
        sa.Column("host_id", sa.String(64), nullable=False),
        sa.Column("moment_id", postgresql.UUID(), nullable=False),
        sa.Column("claim_token", postgresql.UUID(), nullable=False),
        sa.Column("reserved_bytes", sa.BigInteger(), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("host_id"),
        sa.ForeignKeyConstraint(["moment_id"], ["stream_moments.id"], ondelete="CASCADE"),
        sa.CheckConstraint("reserved_bytes > 0", name="bytes"),
    )
    op.add_column("publication_items", sa.Column("moment_id", postgresql.UUID()))
    op.create_foreign_key(None, "publication_items", "stream_moments", ["moment_id"],
                          ["id"], ondelete="CASCADE")
    op.create_index("uq_publication_items_moment_id", "publication_items", ["moment_id"],
                    unique=True, postgresql_where=sa.text("moment_id IS NOT NULL"))


def downgrade():
    # Prevent a schema rollback from silently deleting live history and handoffs.
    op.execute("""
        DO $$ BEGIN
            LOCK TABLE jobs IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM jobs WHERE kind = 'stream') THEN
                RAISE EXCEPTION 'Cannot downgrade while stream jobs exist';
            END IF;
        END $$;
    """)
    op.drop_index("uq_publication_items_moment_id", table_name="publication_items")
    op.drop_constraint(op.f("fk_publication_items_moment_id_stream_moments"),
                       "publication_items", type_="foreignkey")
    op.drop_column("publication_items", "moment_id")
    op.drop_table("stream_disk_reservations")
    op.drop_table("stream_moments")
    op.drop_table("stream_sessions")
    op.drop_constraint(op.f("ck_jobs_kind"), "jobs", type_="check")
