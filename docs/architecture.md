# Architecture

## System shape

The project is a monorepo containing independently deployable components:

- Core: control plane and administrative interface.
- Generator: routing and synthetic GPS generation.
- Analyzer: revision-bound movement analysis, persistence, and semantic corpus creation.
- RAG: embeddings, retrieval, augmentation, and LLM integration.
- Evaluation: ground-truth and answer evaluation.

One PostgreSQL instance provides all persistent state. PostgreSQL coordination replaces a message broker during initial implementation. Future routing, RAG, and evaluation providers must remain configurable.

## PostgreSQL layout

The permanent `core` schema owns test metadata, jobs, locks, and dataset revisions. Each test environment has a schema named `test_<uuid_without_hyphens>`. UUID identifiers are generated in application code or PostgreSQL; names supplied by users are not SQL identifiers.

Components communicate through Core REST APIs for infrastructure operations and job coordination. Components may access their authorized per-test tables directly.

Core owns the per-test synthetic driver identity schema and monotonically
allocates unique `DR-nnn` codes during fenced dataset publication. Analyzer and
RAG read only the nonprivileged driver directory; the UUID remains the
authoritative identity and identity enrichment stays outside GPS detection.

Analyzer's standalone analytical engine has no HTTP or database dependency.
The Analyzer service executes it in a separate worker process. Core owns the
Analyzer result-table migrations, job/lease lifecycle, and atomic fenced
publication; Analyzer's runtime login has read-only access to source inputs and
published results.

Session 07.1 implements explicit RAG embedding ingestion for current,
published Analyzer corpora. Session 07.2 adds synchronous exact-cosine
retrieval against an explicitly selected current corpus and compatible READY
index, with query embedding, deterministic metadata interpretation, driver
identity resolution, and provenance diagnostics. Session 07.3 adds a
server-configured LLM answer path, a bounded citation-labelled context,
validated answers, structured aggregation from published Analyzer APIs, and
per-test answer history. Core owns all per-test schema migrations; RAG reads
published Analyzer data through Analyzer APIs, accesses only its authorized
embedding/vector and answer-history tables, and never reads Ground Truth.
Evaluation remains separate.

The answer and retrieval paths now default to semantic search with explicit
filters. Deterministic date/type interpretation and structured calculations
remain available through an opt-in advanced query mode; driver scope and source
freshness are still validated.

## Infrastructure and dataset states

Infrastructure states: `INITIALIZING`, `MIGRATING`, `READY`, `FAILED`.

Test states: `CREATING`, `EMPTY`, `READY`, `DELETING`, `FAILED`.

Job states: `PENDING`, `RUNNING`, `CANCELLING`, `COMPLETED`, `FAILED`, `CANCELLED`.

These state families are never mixed.

## Concurrency

Initially, one active mutating operation may hold a test lock. Lock acquisition and job registration are atomic in PostgreSQL. Lock leases require heartbeat; stale locks become recoverable. Stale workers cannot publish results if their job or lease is no longer valid.

## Dataset publication

Generator prepares a complete replacement or append result off to the side. Core publishes only after validation and atomic metadata/source replacement. `REPLACE` preserves prior source data until successful publication. `APPEND` adds drivers and histories without modifying existing history. Dataset revisions increase once after successful source modification.

Each dataset revision record includes configuration, seed, generator and configuration versions, and immutable route snapshots.

## Reproducibility

All generated coordinates and event timing derive from a recorded seed and configuration. Route snapshots are immutable and include provider identity, route geometry, and available road attributes. Provider configuration does not silently alter snapshots.

## Security boundaries

Ground truth is owned by Generator and read by Evaluation. Analyzer and RAG may
not read or infer from ground truth. Database roles enforce this boundary where
practical. Secrets enter components through environment variables and are
never committed. Per-request RAG configuration cannot change the credential-
bearing provider endpoint.
