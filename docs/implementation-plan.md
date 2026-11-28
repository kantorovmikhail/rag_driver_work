# Implementation Plan

## Session 00 — Architecture Contracts

- Objective: Establish repository structure, architecture, database/API/configuration contracts, and implementation sequencing.
- Dependencies: none.
- Required inputs: this specification.
- Allowed scope: documentation and contract artifacts only.
- Expected artifacts: repository structure, ADRs, schemas, OpenAPI files, component contracts, and session report.
- Acceptance: schemas and examples validate; boundaries and requirements are documented; no business logic is added.

## Session 01 — Core Infrastructure

- Objective: Implement database service, migrations, test lifecycle, jobs, locks, and Core API/UI foundation.
- Dependencies: Session 00 contracts.
- Required inputs: architecture, Core OpenAPI, core/test schemas, migration policy.
- Allowed scope: `components/core`, Core migrations, Compose configuration as planned.
- Expected artifacts: Core application, Alembic migrations, tests, health endpoints, Core UI foundation.
- Acceptance: isolated schemas, atomic job/lock operations, lifecycle, and readiness work without implementing generation.

## Session 02 — Routing Engine

- Objective: Implement provider abstraction and real-road route resolution/cache.
- Dependencies: Session 00 and Core test metadata conventions.
- Required inputs: generation model, route/config contracts, deployment.
- Allowed scope: routing component or generator routing module, tests, cache.
- Expected artifacts: provider adapter, predefined route data, route snapshot API, tests.
- Acceptance: route snapshots are immutable and reproducible; unsupported truck/road attributes are documented.

## Session 03 — GPS Simulation Engine

- Objective: Implement deterministic synthetic movement, rest, anomaly, and ground-truth generation.
- Dependencies: Sessions 01–02.
- Required inputs: generation model/schema/examples, routing snapshots, database contract.
- Allowed scope: simulation and ground-truth implementation.
- Expected artifacts: simulation package, unit/integration tests, ground-truth publisher.
- Acceptance: sampling-independent anomaly rates, retained prior data on failure, independent ground truth.

## Session 04 — Generator Integration and Web UI

- Objective: Expose generation asynchronously and provide HTMX/Jinja2 configuration/progress UI.
- Dependencies: Sessions 01–03.
- Required inputs: Generator OpenAPI, UI requirements, job/lock contracts.
- Allowed scope: Generator API/UI and job integration.
- Expected artifacts: REST API, UI, cancellation/progress, integration tests.
- Acceptance: all routes and profiles work, only one mutating operation is active, cancellation is safe.

## Session 05 — Integration and Dataset Validation

- Objective: Integrate generation publication and validate source datasets.
- Dependencies: Sessions 01–04.
- Required inputs: dataset lifecycle, test schema, migration policy.
- Allowed scope: Core/Generator integration, validation/export.
- Expected artifacts: validated export files, revision semantics, publication tests.
- Acceptance: replace/append semantics, atomic revision increments, stale-data prevention.

## Session 06.1 — Independent GPS Analysis Engine

- Objective: Implement deterministic, versioned analysis from raw GPS observations only.
- Dependencies: Sessions 01, 05.
- Required inputs: data ownership, test schema, source data.
- Allowed scope: standalone Analyzer engine, CLI, formal analysis contracts, tests, and operational baseline.
- Expected artifacts: configurable detector pipeline, evidence-bearing events, statistics, checksums, exports, documentation, and session report.
- Acceptance: no ground-truth access; raw contract unchanged; revision is retained; deterministic checksums and read-only demo smoke runs where permitted.

## Session 06.2 — Geographic Enrichment and Semantic Chunking

- Objective: Add separately authorized geographic enrichment and transform analyzed events into semantic text chunks.
- Dependencies: Sessions 01, 05, and 06.1.
- Required inputs: approved geographic reference contract, Analyzer event outputs, RAG handoff contract.
- Allowed scope: Analyzer enrichment and chunk generation only.
- Expected artifacts: versioned enrichment/chunk contracts, implementation, and tests.
- Acceptance: no ground-truth access; enrichment is revision-bound and separately authorized; chunk evidence links back to source observations.

## Session 06.3 — Analyzer Integration, Persistence and Web UI

- Objective: Integrate the existing standalone engine as a Core-managed Analyzer service with isolated worker execution, fenced result publication, retained runs, and inspectable semantic corpora.
- Dependencies: Sessions 01, 05, 06.1, and 06.2.
- Required inputs: Core job/lock APIs, authorized per-test database access, semantic document contracts, deployment and UI conventions.
- Allowed scope: Analyzer service, Core publication/migration support, Compose, Analyzer API/UI, persistence and RAG handoff contract.
- Expected artifacts: Analyzer service, normalized per-test result tables, Core-fenced atomic publication, API/OpenAPI contract, UI, tests, documentation, and session report.
- Acceptance: authorized raw-only analysis, process-isolated computation, historical run retention, explicit freshness-aware active corpus selection, and no ground-truth access.

## Session 07 — RAG foundations

- Objective: Deliver versioned embeddings and pgvector storage first, then retrieval/context construction, followed by LLM integration in separately scoped sessions.
- Dependencies: Sessions 05–06.
- Required inputs: RAG boundaries, deployment, API/configuration decisions.
- Allowed scope: RAG and database vector setup, without crossing Core's schema/job ownership or the ground-truth boundary.
- Expected artifacts: embedding provider, Core-migrated vector tables, RAG ingestion API/UI, contracts, tests, and session report.
- Acceptance: explicit ingestion of current published corpora, source revisions fenced, no ground-truth access, no implicit paid provider calls.

### Session 07.1 — Embedding ingestion foundation

Implement protected provider configuration, content-only embedding of
published Analyzer documents, batching/limits, versioned pgvector persistence,
Core-coordinated jobs, and a minimal ingestion UI.

### Session 07.2 — Semantic retrieval engine

Implement query embedding, exact cosine Top-K search, current corpus/index
validation, deterministic Russian query understanding and driver resolution,
metadata/time/evidence filtering, retrieval diagnostics, a REST API, and a
minimal inspection UI. Additive Core-owned per-test schema migrations are
permitted only where the existing published-document schema cannot preserve
required provenance. Do not implement LLM generation or tuning.

### Session 07.3 — LLM answer pipeline

Add a separately configured text-generation provider, capability-verified
model registry, budgeted untrusted-evidence context, citation validation,
structured answer API, per-test history, and a minimal answer-inspection UI.
Use Analyzer's published APIs for calculations only when the full matching
source can be enumerated; otherwise state that evidence is insufficient.
Keep embedding-provider settings separate. Do not expose Ground Truth, execute
model-generated tools/SQL, or claim Top-K completeness.

## Session 08 — Educational RAG demonstration and UI simplification

- Objective: Make the existing evidence-grounded RAG workflow understandable and usable for an educational demonstration.
- Dependencies: Sessions 06–07 and existing published corpora and indexes.
- Allowed scope: Existing component presentation, reliable source selection, actual answer diagnostics, focused tests and documentation.
- Acceptance: English navigation and controls, current compatible search sources, visible citations and inspectable execution details, preserved source data and service boundaries.
- Explicitly excluded: Evaluation service or metrics, retrieval optimization, new analytics, and dataset or corpus modification.

### Session 08 follow-up — semantic question processing

Default to semantic retrieval with explicit filters; retain deterministic
interpretation and supported structured calculations as an opt-in advanced
mode. Preserve exact driver scope and warn that Top-K cannot establish
dataset-wide statistics. No new analytics or data regeneration.

### Session 08 follow-up — Assistant form and answer presentation

Handle empty and invalid HTML date inputs within the Assistant, preserve form
state during in-page submission, render safe readable answers and expandable
sources, and report real loading and errors. Verify the form with mocks and
one explicitly requested live provider-backed demonstration.

## Session 09 — Assignment Delivery

- Objective: Prepare representative data, complete documentation, and demonstration.
- Dependencies: Sessions 01–08.
- Required inputs: acceptance criteria and deliverable checklist.
- Allowed scope: data exports, documentation, release packaging.
- Expected artifacts: 2–3 minute video/link, representative dataset, final validation report.
- Acceptance: all nine requirements have artifacts and no unfinished claim is presented as complete.
