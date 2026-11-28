# Session 04 — Generator Integration & Web UI

## Summary

Implemented the Generator REST and web application, bounded background execution, Core job
coordination, route snapshots, PostgreSQL staging/publication, raw GPS visualization, and
Compose deployment integration.

## Architecture decisions

- Core remains the authoritative job, lock, heartbeat, cancellation, and revision coordinator.
- Simulation runs in a local bounded `ThreadPoolExecutor`; heartbeat renewal remains independent.
- Core owns the atomic publication transaction and validates worker, lease, test, and cancellation state.
- REPLACE is a transactional source-data replacement.
- APPEND remaps synthetic driver IDs with a generation-job namespace and increments revision once.
- Generator runtime database access is restricted and has no ground-truth read grant.

## Created and modified files

Major additions include `components/generator/app/`, `components/generator/Dockerfile`,
Generator static assets/templates, Compose integration, Core publication endpoint, and this report.

## Actual deployment verification

Initial Docker Compose and health endpoints were verified during this session. The host Core port
was subsequently standardized and preserved at `127.0.0.1:18080` by Session 04.1. Generator is
healthy on `127.0.0.1:18081`; routing is healthy on `127.0.0.1:8002`. The internal Core port remains
8080.

Generator route discovery verified:

- short: 215327.03 m, enriched snapshot, available
- northern: 1788082.49 m, enriched snapshot, available
- southern: 4302548.95 m, enriched snapshot, available
- western and full-Kazakhstan: unavailable for 11.5-tonne axle configuration

## Successful publication

The final REPLACE smoke created test `ecbb3494-9507-4c8f-b8b5-1244d5338574`.

- Dataset revision: 1
- Users: 1
- GPS observations: 175
- Ground-truth events: 7
- Generation runs: 1
- Test status: READY
- Job status: COMPLETED

The APPEND smoke used the same test and produced:

- Dataset revision: 2
- Users: 2
- GPS observations: 348
- Ground-truth events: 14
- Generation runs: 2

## Raw GPS verification

A bounded visualization request returned five actual short-route observations for one driver.

## Tests

- Generator routing/simulation suite: 29 passed, 1 skipped.
- Core unit/integration suite: 5 passed, 8 skipped.
- Docker Compose configuration: passed.
- Generator liveness/readiness: passed.
- Routing readiness: passed.
- REPLACE smoke: passed.
- APPEND smoke: passed.

## Remaining limitations

Browser DOM verification was not executed. Cancellation, stale-worker, rollback, and full
REPLACE/APPEND automated publication test matrices remain incomplete. Daily and weekly rest
compliance remains unexhaustively validated. The existing one-second simulator materializes
tuples and observation iterators are not true streaming.
