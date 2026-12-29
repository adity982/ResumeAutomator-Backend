from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint

from .database import Base
from .portfolio_models import utcnow


class JobBoardSync(Base):
    """One row per public employer board; also acts as its refresh lease."""
    __tablename__ = "job_board_syncs"
    key = Column(String(160), primary_key=True)
    status = Column(String(32), default="pending", nullable=False)
    next_due_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    last_success_at = Column(DateTime(timezone=True), nullable=True)
    error = Column(String(240), default="", nullable=False)


class JobPosting(Base):
    """Shared public posting. Contains no user data."""
    __tablename__ = "job_postings"
    __table_args__ = (
        UniqueConstraint("board_key", "external_id", name="uq_posting_external"),
        Index("ix_posting_fingerprint", "board_key", "fingerprint"),
    )
    id = Column(Integer, primary_key=True)
    board_key = Column(String(160), nullable=False)
    external_id = Column(String(120), nullable=False)
    company = Column(String(240), nullable=False)
    title = Column(String(240), nullable=False)
    location = Column(String(240), default="", nullable=False)
    cities = Column(JSON, default=list, nullable=False)
    remote = Column(Boolean, default=False, nullable=False)
    in_india = Column(Boolean, default=False, nullable=False)
    url = Column(String(2048), nullable=False)
    description = Column(Text, default="", nullable=False)
    skills = Column(JSON, default=list, nullable=False)
    level = Column(String(16), default="unknown", nullable=False)
    min_years = Column(Integer, nullable=True)
    content_hash = Column(String(64), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    posted_at = Column(DateTime(timezone=True), nullable=True)
    reposted_from = Column(DateTime(timezone=True), nullable=True)
    first_seen_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_seen_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    closed_at = Column(DateTime(timezone=True), nullable=True, index=True)


class FeedPreference(Base):
    __tablename__ = "feed_preferences"
    user_uid = Column(String(128), ForeignKey("users.uid", ondelete="CASCADE"), primary_key=True)
    data = Column(JSON, default=dict, nullable=False)
    caught_up_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class FeedAction(Base):
    __tablename__ = "feed_actions"
    __table_args__ = (UniqueConstraint("user_uid", "posting_id", name="uq_feed_action"),)
    id = Column(Integer, primary_key=True)
    user_uid = Column(String(128), ForeignKey("users.uid", ondelete="CASCADE"), nullable=False, index=True)
    posting_id = Column(Integer, ForeignKey("job_postings.id", ondelete="CASCADE"), nullable=False)
    state = Column(String(16), nullable=False)
    saved_job_id = Column(Integer, ForeignKey("saved_jobs.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
