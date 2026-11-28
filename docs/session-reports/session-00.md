# Session 00 — Architecture Contracts

## Summary

Session 00 established the GPS Track RAG Assistant repository and formal architecture contracts. It created project documentation, component boundaries, database contracts, JSON schemas, example configurations, Core/Generator OpenAPI specifications, deployment assumptions, ADRs, and an implementation plan. It did not implement application business logic, generate datasets, start containers, or provision infrastructure.

## Architecture decisions

- A single monorepo contains independent Core, Generator, Analyzer, RAG, and Evaluation components.
- PostgreSQL is the initial coordination and persistence system; no broker or cache infrastructure is introduced.
- Core uses the permanent `core` schema; every test uses `test_<uuid_without_hyphens>`.
- Dataset changes use atomic `REPLACE`/`APPEND` publication semantics and monotonically increasing revisions.
- Generator and Evaluation are the only ground-truth readers.
- Routing, embedding, and LLM providers are configurable behind provider abstractions.
- Initial host ports are Core 8080, Generator 8081, Analyzer 8082, RAG 8083, and Evaluation 8084.

## Created and modified files

Created project, component, documentation, contract, schema, example, and ADR files under the repository structure specified for Session 00. Major entry points are [README.md](../../README.md), [PROJECT_DESCRIPTION.md](../../PROJECT_DESCRIPTION.md), [docs/architecture.md](../architecture.md), [docs/implementation-plan.md](../implementation-plan.md), [contracts/api/core.openapi.yaml](../../contracts/api/core.openapi.yaml), [contracts/api/generator.openapi.yaml](../../contracts/api/generator.openapi.yaml), and [contracts/database/test-schema.md](../../contracts/database/test-schema.md).

## Actual validation results

Validation commands were executed locally in the workspace:

- All four JSON Schema files parsed and passed `Draft202012Validator.check_schema`.
- All four example configurations parsed as JSON and passed validation against `generation-config.schema.json`.
- Both OpenAPI YAML files parsed successfully with PyYAML and passed minimum structure checks: Core has 11 paths and Generator has 10 paths.
- The `openapi-spec-validator` Python package was unavailable, so full OpenAPI semantic validation was not executed.
- The required repository file check initially reported only the missing session report; the report was then created.
- A final workspace validation passed: 8 JSON files, 4 JSON Schemas, 4 examples, 2 OpenAPI YAML files, and local Markdown links across 27 Markdown files.
- Ground-truth isolation is documented in data ownership and component-boundary contracts.
- No Docker containers were started and no external infrastructure was provisioned.

No claim is made that the OpenAPI documents passed a standards validator that was not installed.

## Consistency checks

- Raw `location_history` preserves `driver_id`, `recorded_at`, `latitude`, and `longitude` without derived fields.
- Test identifiers use UUID-derived schema names; user names are not identifiers.
- API timestamps use ISO 8601; database timestamps use `TIMESTAMPTZ`.
- Coordinates use WGS84 latitude/longitude; distances use meters and speeds use km/h.
- Job states remain separate from infrastructure and test states.
- Ground truth is absent from Analyzer and RAG component responsibilities.
- The 2–3 minute video remains explicitly unresolved and is not claimed complete.

## Unresolved architectural questions

- Concrete Core worker/executor mechanism.
- Production routing provider and whether it supports truck profiles/reliable road attributes.
- Embedding model/provider and vector dimensions.
- DIAL/other LLM provider configuration and credentials source.
- Future migration ownership for dynamically created test schemas.
- Route snapshot retention and pruning policy.
- Concrete lock heartbeat duration and stale-worker timeout.
- Whether route provider cache should use filesystem volume or provider-specific cache behavior.
- RAG UI framework beyond the permitted future Streamlit option.

## Assumptions and limitations

- Minor defaults such as Monday 00:00 local-time week boundaries and 45-minute default break duration are documented as simulation assumptions.
- Kazakh cities are represented as route endpoints, but route geometry is not generated in Session 00.
- The `CUSTOM` and `MIXED` profiles require future algorithmic decisions.
- Reduced weekly rest is contractually disabled.
- Driving/rest rules are educational simulation assumptions, not legal compliance validation.
- A standards-grade OpenAPI validator and JSON reference/link checker were not available to this session.

## Readiness assessment for Session 01

The repository is ready for independent implementation of Core infrastructure. Session 01 should validate the real database environment, create migrations, implement `core.test_environments`, `core.jobs`, `core.test_locks`, test schemas, state transitions, and basic REST endpoints.

## Recommended input documents for Session 01

- [Architecture](../architecture.md)
- [Core OpenAPI](../../contracts/api/core.openapi.yaml)
- [Core database contract](../../contracts/database/core-schema.md)
- [Test database contract](../../contracts/database/test-schema.md)
- [Migration policy](../../contracts/database/migration-policy.md)
- [Data ownership](../../contracts/database/data-ownership.md)
- [Test lifecycle](../test-lifecycle.md)
- [Implementation plan](../implementation-plan.md)
