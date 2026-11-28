# Session 01 — Core Infrastructure

## Summary

Session 01 implemented the Core control plane, PostgreSQL infrastructure, test-schema lifecycle, job and lock coordination, Jinja2/HTMX administration, migrations, and deployment configuration.

## Created and modified files

Created:

- `docker-compose.yml`
- `components/core/Dockerfile`
- `components/core/pyproject.toml`
- `components/core/alembic.ini`
- `components/core/app/*`
- `components/core/migrations/*`
- `components/core/tests/*`
- `docs/session-reports/session-01.md`

Modified:

- `.env.example`
- `README.md`
- `components/core/README.md`
- `docs/deployment.md`
- `contracts/api/core.openapi.yaml`

## Implemented functionality

- PostgreSQL 16 with pgvector.
- Permanent `core` schema and Alembic migration `001_initial_core`.
- Core test environment, job, and lock tables.
- Independent test schemas named `test_<uuid_without_hyphens>`.
- Initial test tables: `users`, `location_history`, `generation_runs`, `ground_truth_events`, and `route_snapshots`.
- Test creation, listing, statistics, deletion, and active-lock protection.
- Job registration, listing, start, progress, heartbeat, cancellation request, completion, failure, and stale recovery.
- PostgreSQL lock leases and worker/lease fencing.
- Database roles for Core, Generator, Analyzer, RAG, and Evaluation.
- Analyzer and RAG ground-truth table revoke grants.
- REST API, Swagger UI, liveness/readiness, and lightweight HTMX dashboard.

## Actual Docker results

- `docker compose config`: passed.
- `docker compose build core`: passed.
- `docker compose build`: passed.
- `docker compose up -d --build`: started PostgreSQL but Core binding at `127.0.0.1:8080` was rejected because port 8080 was already occupied by an existing host listener.
- PostgreSQL remained healthy.
- Core was started on the project network through Compose with temporary host port `127.0.0.1:18080:8080`.
- Final temporary Core readiness returned HTTP 200 at `http://127.0.0.1:18080/health/ready`.

The host listener on port 8080 was not modified.

## Database migration results

The Core migration created the permanent `core` schema and all initial Core tables successfully. Test creation applied test migration version `001` and created all five required contract tables.

## API validation

- Core OpenAPI contract: passed `openapi-spec-validator`.
- Generator OpenAPI contract: passed `openapi-spec-validator`.
- Docker Compose configuration: passed.

## Unit test results

`components/core/tests/test_unit.py`: 5 tests passed.

## Integration test results

PostgreSQL integration tests executed inside the Compose network: 3 tests passed.

Covered:

- Isolated test schema creation and deletion.
- Concurrent job registration/lock conflict.
- Heartbeat renewal.
- Ground-truth access denial for the Analyzer role.

## Smoke test results

Actual REST smoke checks passed:

- Core liveness and readiness.
- Two test environments created.
- Separate test schemas created.
- Competing job registration returned HTTP 409.
- Deletion while an active lock existed returned HTTP 409.
- Heartbeat renewal returned HTTP 200.
- Job completion returned status `COMPLETED`.
- Deletion after completion succeeded.
- The second test remained available and unchanged.

## Architecture decisions

- Core remains the sole owner of migration and job/lock coordination.
- Job ownership uses `worker_id` plus a unique `lease_token`.
- Stale jobs are recovered by expiration time and become `FAILED` or `CANCELLED`.
- Cancellation preserves the lock until the worker confirms `CANCELLED`.
- Dataset publication is represented as a single transactional service operation for future Generator integration; no dataset generation is implemented.
- Component roles are prepared as `NOLOGIN` roles for least-privilege integration.

## Known limitations

- The normal host port 8080 remained unavailable because of an existing listener outside this project.
- Core is currently running temporarily at `http://127.0.0.1:18080`.
- Runtime component role credentials are not provisioned as LOGIN roles.
- Generator publication accepts the publication contract but does not yet receive or write an actual dataset.
- Route cache and future component services are not implemented.

## Manual startup

```bash
cp .env.example .env
# Set POSTGRES_PASSWORD before first startup.
docker compose up -d --build
```

After removing or relocating the unrelated process on port 8080, access:

- Web interface: `http://localhost:8080`
- Swagger: `http://localhost:8080/docs`
- Liveness: `http://localhost:8080/health/live`
- Readiness: `http://localhost:8080/health/ready`

Shutdown without deleting PostgreSQL data:

```bash
docker compose down
```

Do not use `docker compose down -v`.

## Future Generator integration contract

Generator registers a job with Core, receives `worker_id` and `lease_token`, renews the lease, and updates progress with the fencing pair. Publication must occur in the same PostgreSQL transaction as revision increment and job completion. A stale worker cannot publish after lease expiration or transfer because all publication writes must verify the current job, worker, lease token, and unexpired lease.
