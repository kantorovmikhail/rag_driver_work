# Core

## Responsibility

Control-plane implementation for database readiness, migrations, test environments, jobs, locks, dataset metadata, REST APIs, and Jinja2/HTMX administration.

## Database access

Core owns `core.test_environments`, `core.jobs`, `core.test_locks`, migrations, and test statistics. It may coordinate test schemas and metadata but does not generate or analyze source GPS content.

## Implemented in Session 01

- FastAPI REST API and Jinja2/HTMX administrative interface.
- PostgreSQL readiness and pgvector validation.
- Alembic Core migrations and independent test-schema migrations.
- Test environment, job, lock, heartbeat, cancellation, stale recovery, and statistics management.
- PostgreSQL-backed fencing tokens and atomic job/lock registration.
- Component role conventions and ground-truth isolation grants.

Run through the project-level Docker Compose configuration.
