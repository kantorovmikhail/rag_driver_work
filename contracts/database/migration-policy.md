# Migration Policy

Core migrations use Alembic and apply in a permanent `core` schema. Test schemas use versioned templates but are never named from user input.

Every migration must be forward-reversible or provide an explicit compatibility strategy. Core distinguishes infrastructure, test, and data states. It must verify required PostgreSQL extensions before migrations can transition infrastructure to `READY`.

Test creation and deletion operations must be transactional where PostgreSQL supports it. Deletion must not start or finish if a valid active mutating lock exists.

Core applies versioned test-schema changes from `migrate_test_schema` at
initialization and on test creation. Existing test schemas must receive the
same changes idempotently. Driver identity backfills are restricted to
recognized legacy synthetic placeholders; meaningful names are preserved and
unknown-origin records do not receive invented names. Core owns the monotonic
driver-code allocator and its per-schema uniqueness constraint. Component
runtime roles do not receive write access to identity or allocator records.

Test-schema migration `005` adds `semantic_documents.source_interval_ids`
with an empty JSONB-array default for existing rows. New semantic publication
persists the interval identifiers already present in document provenance.
This is additive, retains historical data, and does not alter raw GPS,
published vector values, or index lifecycle state.

Analyzer, RAG, and Evaluation schema additions must declare source dataset revision and preserve data from previous revisions until explicitly retired. Core owns and applies Analyzer result-table migration `004`, including on existing test schemas; Analyzer runtime is read-only. RAG receives only published semantic corpus/document and active-selection reads. Analyzer publication must be atomic with successful Core job completion and lease release. Migrations must not silently alter raw `location_history`.
