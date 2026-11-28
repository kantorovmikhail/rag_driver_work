# Acceptance Criteria

## Session 00

- Required project directories and files exist.
- Architecture records the one-database, per-test-schema, REST coordination, and PostgreSQL-lock decisions.
- Core and Generator OpenAPI 3.1 specifications cover required operations.
- JSON examples conform to JSON Schemas.
- JSON and YAML contracts parse.
- Component boundaries prohibit ground-truth access by Analyzer and RAG.
- Session 00 report records actual validation commands and limitations.

## Educational requirement coverage

| Requirement | Session 00 artifact | Future implementation |
|---|---|---|
| Markdown project description | PROJECT_DESCRIPTION.md | Final delivery refinements |
| Representative source dataset | contracts/examples and data/README | Session 05 exports |
| Local PostgreSQL vector search | docs/deployment.md | Sessions 01 and 07.1–07.2 |
| Embeddings client | docs/embedding-integration.md | Session 07.1 |
| Automated processing/ingestion | architecture/component plan | Sessions 05–07 |
| DIAL-compatible or configurable LLM | architecture and RAG plan | Session 07 |
| User interface | Core/Generator UI requirements | Sessions 04, 08 |
| Complete RAG pipeline | architecture and plan | Session 07.3 |
| 2–3 minute video | PROJECT_DESCRIPTION placeholder limitation | Session 09 |

## Session 07.2 — Semantic retrieval

- REST retrieval requires an explicitly selected current published corpus and a compatible READY index.
- Query vectors use the selected index's provider/model/dimensions; exact pgvector cosine search returns stable Top-K ordering.
- Driver, temporal, document-type, and evidence-quality constraints apply before ranking.
- Ambiguous/unknown driver names and unsupported temporal expressions require clarification rather than broad unfiltered search.
- Retrieval responses include source/index provenance, filters, provider/timing diagnostics, cosine distance/similarity, and completeness limitations.
- The inspection UI renders over HTTP without replacing the embedding-ingestion interface.
- RAG has no Ground Truth access; historical vectors are not regenerated during retrieval.

## Session 07.3 — LLM answer pipeline

- Generation uses a server-owned, independently configured provider and a bounded model capability registry.
- Ambiguous identity, stale/incompatible source selection, and empty eligible sets do not call the generation provider.
- Context is token-budgeted, request-local citation IDs are validated, and generated output must match the declared response schema.
- Structured calculations enumerate the full applicable Analyzer source and clearly distinguish them from Top-K evidence; unsupported calculations return insufficient evidence.
- Answer history is isolated per test, Core-owned, and bounded to 100 records per test.
- RAG and Analyzer do not access Ground Truth; no generated SQL or tool execution occurs.
- API/configuration, database grants, UI, tests, provider usage, and actual limitations are recorded in the Russian session report.
