# Versioned pgvector Storage

Core migrates four embedding-owned tables in each `test_<uuid>` schema:
`embedding_indexes`, `embedding_runs`, `document_embeddings`, and
`embedding_vector_cache`. Runtime RAG does not execute DDL and cannot update
run/index publication metadata. Its inherited `rag` role has SELECT access to
published sources and run/index metadata, and read/write access only to vector
and cache rows.

An index identity is deterministic over corpus ID/checksum, source revision
and identity snapshot, provider/model, requested dimensions, effective
configuration checksum, and input policy/version. `model_version` remains null
unless the provider supplies a stable revision. A configuration or input
policy change creates a distinct index. Index vectors are keyed by index and
document and retain the source content checksum, exact embedded-text checksum,
dimensions, and a SHA-256 checksum of the values stored in pgvector.

pgvector stores single-precision components. The service validates and
normalizes vectors to the representable float32 values before calculating the
stored-vector checksum, so cache verification is stable after a database
round-trip. Session 07.2 uses PostgreSQL's exact `<=>` cosine-distance operator
over the eligible document set, ordering by distance and stable document UUID.
It reports similarity only as `1 - cosine_distance`, not as probability or
confidence.

Core's publication transaction verifies that all expected documents have
exactly one compatible vector, the corpus is still published and current, and
the job lease remains valid. Revision/identity changes mark ready indexes
stale; historical rows are retained. The RAG database login has no access to
`ground_truth_events`, Core jobs/locks, or dataset-generation configuration.
