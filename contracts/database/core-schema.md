# Core Database Contract

## Schema

The permanent service schema is `core`.

## `core.test_environments`

| Column | Type | Null | Constraint / index |
|---|---|---:|---|
| id | UUID | no | primary key |
| name | VARCHAR(100) | no | unique within Core |
| description | TEXT | yes |  |
| schema_name | VARCHAR(63) | no | unique; derived only by Core |
| status | VARCHAR(32) | no | `CREATING`, `EMPTY`, `READY`, `DELETING`, `FAILED` |
| dataset_revision | INTEGER | no | default 0, check >= 0 |
| created_at | TIMESTAMPTZ | no | UTC |
| updated_at | TIMESTAMPTZ | no | UTC |

## `core.jobs`

| Column | Type | Null | Constraint / index |
|---|---|---:|---|
| id | UUID | no | primary key |
| test_id | UUID | yes | foreign key to test environments |
| component | VARCHAR(32) | no | e.g. `core`, `generator`, `analyzer`, `rag`, `evaluation` |
| job_type | VARCHAR(64) | no |  |
| status | VARCHAR(32) | no | pending/running/cancelling/completed/failed/cancelled enum |
| progress | NUMERIC(5,2) | no | 0–100 |
| configuration | JSONB | no | effective configuration |
| result | JSONB | yes |  |
| error_details | JSONB | yes |  |
| created_at | TIMESTAMPTZ | no | UTC |
| started_at | TIMESTAMPTZ | yes | UTC |
| finished_at | TIMESTAMPTZ | yes | UTC |
| heartbeat_at | TIMESTAMPTZ | yes | UTC |
| cancellation_requested | BOOLEAN | no | default false |
| worker_id | UUID | yes | identifies worker |

Indexes: test/status, status/heartbeat, created timestamp.

## `core.test_locks`

| Column | Type | Null | Constraint / index |
|---|---|---:|---|
| test_id | UUID | no | primary key and foreign key |
| job_id | UUID | no | foreign key to jobs |
| worker_id | UUID | no |  |
| acquired_at | TIMESTAMPTZ | no | UTC |
| expires_at | TIMESTAMPTZ | no | UTC |
| lease_token | UUID | no | unique |

Atomic registration acquires a lock and inserts/updates job metadata in one transaction. Mutating operation is active only while status permits and lease is unexpired.
