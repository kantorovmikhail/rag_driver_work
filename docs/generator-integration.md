# Generator Integration

The Generator component owns route selection, synthetic GPS simulation, staging, validation,
and publication of source datasets into selected test schemas. Core remains the authoritative
job and lock coordinator.

## Start

```bash
cp .env.example .env
docker compose up -d --build
```

The default URLs are `http://127.0.0.1:18081` for Generator and
`http://127.0.0.1:18080` for Core. Core and Generator bind to localhost.

## Execution

Generation runs in a bounded local worker pool outside the HTTP request handler. Core supplies
the worker identity and lease token; the worker renews the lease independently and checks
cancellation before and during simulation.

Stages are configuration validation, route preparation, GPS simulation, staging, validation,
and publication. Staging files are job-specific and cleaned after terminal execution.

The Generator form supports a uniform profile, an explicit profile per driver, or seeded
weighted random per-driver assignment. Random profile probabilities default to CALM 30%,
MODERATE 50%, and AGGRESSIVE 20%, and must total 100%. The seeded preview is generated with
the same deterministic algorithm as the submitted per-driver overrides. Assignment mode,
probabilities, seed, and resolved overrides are recorded in the effective job configuration.
The seed can be generated from the form without starting generation.

Generation fails unless every requested driver completes and aggregate validation succeeds.
Failure details retain the common `code`/`message` API shape and include the execution stage,
job/test IDs, route snapshot ID/checksum, request ID, and validation rule details when
available. Validation failures also include the affected synthetic driver/profile, actual and
allowed values, timestamp, and the complete list of validation issues.

## Publication

`REPLACE` removes the selected test's users, raw observations, ground truth, route snapshots,
and generation run data before inserting the validated replacement. `APPEND` preserves existing
source data and remaps synthetic APPEND driver IDs into a job-specific namespace to prevent
identifier collisions.

Core publishes source rows and metadata in one database transaction with lease, worker,
cancellation, revision, test status, and lock checks. A stale or cancelled worker cannot commit.

Core's active-dataset GPS endpoints are `GET /api/v1/tests/{test_id}/gps/drivers`
and `GET /api/v1/tests/{test_id}/gps/tracks`. The latter requires one or more
driver UUIDs and accepts timezone-aware `start_at`/`end_at`, a dataset revision,
and a bounded per-driver display-point limit (100–2,000). It reads only the
selected test schema and active `location_history`; it never joins ground truth.
The test-details page defaults to the full historical dataset range.

## Database security

The `generator_runtime` login can read only `location_history` for the legacy bounded GPS
preview endpoint; it has no access to user identities, generation configuration, ground truth,
route snapshots, or Core tables. Job coordination and fenced publication are performed through
Core's API. The existing `generator` NOLOGIN role retains the per-test source-table grants.
Analyzer and RAG receive explicit read grants only on `users` and
`location_history`, not `generation_runs`, route snapshots, or ground truth.
Evaluation may read `users`, `generation_runs`, and ground truth.

## Known limitations

- The internal simulation step is one second.
- Split breaks, split daily rest, and reduced weekly rest are rejected.
- Driving/rest rules are educational constraints and are not certified legal compliance.
- The existing observer iterators wrap materialized tuples, not streamed observations.
- City classification is heuristic.
- Western and full-Kazakhstan routes are unavailable with the default 11.5-tonne axle setup.
