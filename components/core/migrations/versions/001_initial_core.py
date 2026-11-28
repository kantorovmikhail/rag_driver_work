"""Create permanent Core schema and tables."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS core")
    op.create_table(
        "test_environments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("description", sa.Text()),
        sa.Column("schema_name", sa.String(63), nullable=False, unique=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("dataset_revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('CREATING','EMPTY','READY','DELETING','FAILED')", name="test_status_valid"),
        sa.CheckConstraint("dataset_revision >= 0", name="test_revision_nonnegative"),
        sa.CheckConstraint("schema_name ~ '^test_[0-9a-f]{32}$'", name="test_schema_name_format"),
        schema="core",
    )
    op.create_table(
        "jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("test_id", UUID(as_uuid=True), sa.ForeignKey("core.test_environments.id", ondelete="CASCADE")),
        sa.Column("component", sa.String(32), nullable=False),
        sa.Column("job_type", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("progress", sa.Numeric(5, 2), nullable=False, server_default="0"),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON()),
        sa.Column("error_details", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("cancellation_requested", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("worker_id", UUID(as_uuid=True)),
        sa.CheckConstraint("status IN ('PENDING','RUNNING','CANCELLING','COMPLETED','FAILED','CANCELLED')", name="job_status_valid"),
        sa.CheckConstraint("progress >= 0 AND progress <= 100", name="jobs_progress_range"),
        sa.CheckConstraint("component IN ('core','generator','analyzer','rag','evaluation')", name="job_component_valid"),
        schema="core",
    )
    op.create_index("ix_jobs_test_status", "jobs", ["test_id", "status"], unique=False, schema="core")
    op.create_index("ix_jobs_status_heartbeat", "jobs", ["status", "heartbeat_at"], unique=False, schema="core")
    op.create_index("ix_jobs_created_at", "jobs", ["created_at"], unique=False, schema="core")
    op.create_table(
        "test_locks",
        sa.Column("test_id", UUID(as_uuid=True), sa.ForeignKey("core.test_environments.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("job_id", UUID(as_uuid=True), sa.ForeignKey("core.jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("worker_id", UUID(as_uuid=True), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_token", UUID(as_uuid=True), nullable=False, unique=True),
        schema="core",
    )


def downgrade() -> None:
    op.drop_table("test_locks", schema="core")
    op.drop_index("ix_jobs_created_at", table_name="jobs", schema="core")
    op.drop_index("ix_jobs_status_heartbeat", table_name="jobs", schema="core")
    op.drop_index("ix_jobs_test_status", table_name="jobs", schema="core")
    op.drop_table("jobs", schema="core")
    op.drop_table("test_environments", schema="core")
