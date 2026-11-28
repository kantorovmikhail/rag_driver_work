# Component Boundaries

## Core

Core is the control plane. It verifies PostgreSQL availability and extensions, applies migrations, creates/deletes test schemas, and manages test/job/lock metadata. Core exposes REST APIs and a future Jinja2/HTMX administration UI.

Core may access all core tables and infrastructure definitions. It may coordinate test data lifecycle but does not generate GPS observations or analyze ground truth.

## Generator

Generator may read test availability through Core and write authorized synthetic tables for a selected test. It creates users, location history, generation runs, route snapshots, and ground truth.

Generator must not create or delete test environments. Generator may not read existing ground truth as Analyzer or RAG input, although its own generation role creates and stores it.

## Analyzer

Analyzer reads only authorized nonprivileged `users` identity fields and complete `location_history` for a selected source dataset revision. Its standalone engine remains independent of HTTP and PostgreSQL; the service executes it in a separate worker process. Core owns Analyzer result-table migrations and atomically publishes output behind the job lease fence. Analyzer's runtime database login has read-only source and published-result access. It must not read `ground_truth_events`, generation metadata, route snapshots, or modify driver identity records.

## RAG

Session 07.1 RAG explicitly embeds current, published Analyzer documents.
Session 07.2 adds synchronous exact-cosine retrieval over a specifically
selected current corpus and READY index. It resolves drivers through Core's
nonprivileged directory API, applies typed metadata constraints in PostgreSQL
before Top-K, and revalidates source freshness before returning results.
Session 07.3 adds context construction and LLM generation using only returned
published evidence, plus bounded structured calculations using Analyzer's
published events/documents APIs. Its restricted runtime login can read source
corpora/documents and run/index metadata, write vector/cache rows, and access
only Core-created per-test answer-history records. It cannot access Core
jobs/locks or ground truth. Evaluation remains separate.
Semantic search is the default; deterministic interpretation and supported
structured calculations are opt-in. Explicit filters and detected driver
references remain constrained to the selected dataset.

## Evaluation

Evaluation may compare Generator ground truth and Analyzer/RAG outputs for the same test and dataset revision. It owns evaluation reports and metrics.

## Forbidden dependencies

| Component | May read | Must not read |
|---|---|---|
| Core | Core metadata, test statistics | Ground truth as an analysis input |
| Generator | Route providers, Core APIs | Core infrastructure internals |
| Analyzer | Raw GPS, source metadata | Ground truth |
| RAG | Published Analyzer corpus, Core job APIs, vector/cache rows | Ground truth, Core job tables, generation configuration |
| Evaluation | Ground truth, outputs | No restriction within evaluation role |
