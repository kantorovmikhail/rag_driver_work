# Test Environment Lifecycle

## Infrastructure states

- `INITIALIZING`: database service and service account are being prepared.
- `MIGRATING`: Core migrations are being applied.
- `READY`: Core and required extensions are available.
- `FAILED`: infrastructure readiness could not be established.

## Test states

- `CREATING`: schema and initial metadata are being provisioned.
- `EMPTY`: schema exists but no successful source dataset has been published.
- `READY`: source data is available and usable.
- `DELETING`: deletion is in progress.
- `FAILED`: creation or deletion could not complete safely.

## Create

1. Validate name and description.
2. Generate a UUID and derive `test_<uuid_without_hyphens>`.
3. Atomically create environment metadata.
4. Provision the isolated schema and initial tables.
5. Transition to `EMPTY` only after validation.

## Delete

Deletion is allowed only when no active mutating job holds a valid lock. It removes only the selected test schema and associated Core metadata/jobs/statistics. It must not alter another test or the permanent service schema.

## Job lifecycle

Jobs move through `PENDING`, `RUNNING`, `CANCELLING`, `COMPLETED`, `FAILED`, or `CANCELLED`. A cancellation request sets `CANCELLING`; workers stop safely and publish `CANCELLED` only if the job and lease are valid.
