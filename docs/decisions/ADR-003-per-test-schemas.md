# ADR-003: One Schema per Test Environment

## Status

Accepted for Session 00.

## Decision

Use the permanent `core` schema and one UUID-derived schema per test: `test_<uuid_without_hyphens>`.

## Rationale

Schema isolation supports test deletion and reduces cross-test accidental access.

## Consequences

User names are metadata only and are never used as SQL identifiers. Migration tooling must support both permanent and test schemas.
