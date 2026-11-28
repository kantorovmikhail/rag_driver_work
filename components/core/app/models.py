from sqlalchemy import Column, String, Text, Integer, Numeric, Boolean, DateTime, JSON, ForeignKey, UniqueConstraint, CheckConstraint, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declarative_base

Base = declarative_base()


class TestEnvironment(Base):
    __tablename__ = "test_environments"
    __table_args__ = (
        {"schema": "core"},
    )

    id = Column(UUID(as_uuid=True), primary_key=True)
    name = Column(String(100), nullable=False, unique=True)
    description = Column(Text)
    schema_name = Column(String(63), nullable=False, unique=True)
    status = Column(String(32), nullable=False)
    dataset_revision = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("progress >= 0 AND progress <= 100", name="jobs_progress_range"),
        Index("ix_jobs_test_status", "test_id", "status"),
        Index("ix_jobs_status_heartbeat", "status", "heartbeat_at"),
        Index("ix_jobs_created_at", "created_at"),
        {"schema": "core"},
    )

    id = Column(UUID(as_uuid=True), primary_key=True)
    test_id = Column(UUID(as_uuid=True), ForeignKey("core.test_environments.id", ondelete="CASCADE"))
    component = Column(String(32), nullable=False)
    job_type = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False)
    progress = Column(Numeric(5, 2), nullable=False, default=0)
    configuration = Column(JSON, nullable=False)
    result = Column(JSON)
    error_details = Column(JSON)
    created_at = Column(DateTime(timezone=True), nullable=False)
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))
    heartbeat_at = Column(DateTime(timezone=True))
    cancellation_requested = Column(Boolean, nullable=False, default=False)
    worker_id = Column(UUID(as_uuid=True))


class TestLock(Base):
    __tablename__ = "test_locks"
    __table_args__ = (
        UniqueConstraint("lease_token", name="test_locks_lease_token_key"),
        {"schema": "core"},
    )

    test_id = Column(UUID(as_uuid=True), ForeignKey("core.test_environments.id", ondelete="CASCADE"), primary_key=True)
    job_id = Column(UUID(as_uuid=True), ForeignKey("core.jobs.id", ondelete="CASCADE"), nullable=False)
    worker_id = Column(UUID(as_uuid=True), nullable=False)
    acquired_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    lease_token = Column(UUID(as_uuid=True), nullable=False)
