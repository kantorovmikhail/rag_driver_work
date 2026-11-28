# Project Description

## Main idea

GPS Track RAG Assistant demonstrates how synthetic truck GPS history can be transformed into semantic evidence and used to answer operational questions through retrieval-augmented generation. Each test environment is isolated and contains raw observations, independently generated ground truth, semantic documents, embeddings, and evaluation results.

## Educational concepts

- Isolated reproducible test environments.
- Synthetic geospatial simulation over real road geometry.
- GPS event detection and semantic chunking.
- PostgreSQL-backed vector retrieval with pgvector.
- Context-augmented LLM answers.
- Independent ground-truth evaluation.
- Recall@K, Precision@K, and RAG-vs-no-RAG answer comparison.

## Design

Core owns infrastructure metadata, test lifecycle, jobs, locks, and migrations. Generator owns route selection and simulation. Analyzer creates semantic text only from raw GPS observations. RAG owns embedding and retrieval; LLM generation and Evaluation remain later capabilities. Evaluation compares analyzer and RAG results with generator-produced ground truth.

The monorepo allows independent component delivery while preserving shared database and API contracts.

## Dataset concept

Representative datasets are synthetic and must never contain real drivers or private GPS histories. Initial source datasets consist of synthetic users and WGS84 location observations. Independent ground truth records trips, driving, breaks, rests, speeding, GPS failures, and city transitions.

## Technical details

- One PostgreSQL instance with a permanent `core` service schema.
- One UUID-derived schema per test environment.
- UTC timestamps and ISO 8601 API timestamps.
- Raw GPS table with driver ID, timestamp, latitude, and longitude only.
- PostgreSQL coordination for jobs and lock leases.
- Immutable route snapshots for reproducibility.
- Configurable routing, embedding, and LLM providers.

## Requirements

1. Markdown project description: this document.
2. Representative source dataset files: example configurations and future generated exports, without real personal data.
3. Local PostgreSQL vector search: implemented with pgvector in [docs/deployment.md](docs/deployment.md).
4. Embeddings client: implemented in RAG Session 07.1.
5. Automated processing and ingestion: future Core/Analyzer/RAG sessions.
6. DIAL-compatible or configurable LLM client: future RAG Session 07 artifact.
7. User interface: future Generator and RAG interfaces.
8. Complete RAG pipeline: retrieval is implemented; LLM integration remains future work.
9. 2–3 minute demonstration video: pending assignment delivery; no video link is claimed yet.

## Limitations

- Session 00 does not implement application logic or generate data.
- Routing quality depends on provider truck-profile support and road attributes.
- Driving/rest rules are simulation assumptions, not a legal compliance engine.
- Reduced weekly rest is disabled until compensation tracking is implemented.
- The LLM provider and embedding model remain configurable architecture decisions.
