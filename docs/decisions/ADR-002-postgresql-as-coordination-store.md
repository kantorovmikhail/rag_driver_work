# ADR-002: PostgreSQL for Coordination

## Status

Accepted for Session 00.

## Decision

Use PostgreSQL jobs, locks, and metadata for initial async coordination. Do not introduce a broker or cache infrastructure for the initial implementation.

## Rationale

PostgreSQL already supplies persistence and transactional primitives, and the initial scale does not justify additional infrastructure.

## Consequences

Lock leases, heartbeats, stale-worker recovery, and atomic publication must be implemented by Core. The concrete worker mechanism remains a Core implementation decision.
