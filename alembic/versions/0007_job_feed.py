"""Shared public job postings and private per-user feed state."""
from alembic import op
import sqlalchemy as sa

revision = "0007_job_feed"
down_revision = "0006_linkedin"
branch_labels = None
depends_on = None


def moment(name, nullable=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade():
    op.create_table("job_board_syncs",
        sa.Column("key", sa.String(160), primary_key=True),
        sa.Column("status", sa.String(32), nullable=False),
        moment("next_due_at"),
        moment("last_success_at", True),
        sa.Column("error", sa.String(240), nullable=False))
    op.create_index("ix_job_board_syncs_next_due_at", "job_board_syncs", ["next_due_at"])
    op.create_table("job_postings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("board_key", sa.String(160), nullable=False),
        sa.Column("external_id", sa.String(120), nullable=False),
        sa.Column("company", sa.String(240), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("location", sa.String(240), nullable=False),
        sa.Column("cities", sa.JSON(), nullable=False),
        sa.Column("remote", sa.Boolean(), nullable=False),
        sa.Column("in_india", sa.Boolean(), nullable=False),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("skills", sa.JSON(), nullable=False),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("min_years", sa.Integer(), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        moment("posted_at", True),
        moment("reposted_from", True),
        moment("first_seen_at"),
        moment("last_seen_at"),
        moment("closed_at", True),
        sa.UniqueConstraint("board_key", "external_id", name="uq_posting_external"))
    op.create_index("ix_posting_fingerprint", "job_postings", ["board_key", "fingerprint"])
    op.create_index("ix_job_postings_closed_at", "job_postings", ["closed_at"])
    op.create_table("feed_preferences",
        sa.Column("user_uid", sa.String(128), sa.ForeignKey("users.uid", ondelete="CASCADE"), primary_key=True),
        sa.Column("data", sa.JSON(), nullable=False),
        moment("caught_up_at"))
    op.create_table("feed_actions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_uid", sa.String(128), sa.ForeignKey("users.uid", ondelete="CASCADE"), nullable=False),
        sa.Column("posting_id", sa.Integer(), sa.ForeignKey("job_postings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("saved_job_id", sa.Integer(), sa.ForeignKey("saved_jobs.id", ondelete="SET NULL"), nullable=True),
        moment("created_at"),
        sa.UniqueConstraint("user_uid", "posting_id", name="uq_feed_action"))
    op.create_index("ix_feed_actions_user_uid", "feed_actions", ["user_uid"])


def downgrade():
    for table in ("feed_actions", "feed_preferences", "job_postings", "job_board_syncs"):
        op.drop_table(table)
