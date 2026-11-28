# Semantic Retrieval and Answers (Sessions 07.2–07.3)

RAG exposes bounded synchronous retrieval without an LLM:

```http
POST /api/v1/tests/{test_id}/retrieval/search
```

Every request explicitly identifies one published corpus and one embedding
index. The API validates the READY test, current corpus revision/checksum and
driver-identity checksum, index ownership/state, provider/model, cosine metric,
dimensions, input policy, expected document count, and vector count. It never
falls back to an active or historical index. Freshness is checked again after
the provider call and vector query; results are discarded if the source became
stale.

## Baseline behavior

- Strategy: `exact-cosine`, version `1.0.0`.
- Query embedding: the provider/model/dimensions recorded by the selected index.
  The provider endpoint and credentials remain server-controlled.
- Search: PostgreSQL pgvector `<=>`, exact over documents with matching index,
  corpus, source content checksum, and vector dimensions.
- Ordering: cosine distance ascending, then document UUID ascending.
- Default `top_k`: 10; accepted range: 1–100.
- Similarity is returned as `1 - cosine_distance`; it is not confidence or a
  calibrated probability. No default similarity threshold is applied.
- Metadata filters are evaluated in SQL before Top-K. There is no lexical or
  cross-encoder reranking.
- Maximum query text is 4,000 characters and 8,191 local `cl100k_base` tokens.
  Query vectors are not persistently cached.

The request, response, and machine-readable error shapes are specified in
[retrieval-request.md](../contracts/retrieval-request.md) and
[rag.openapi.yaml](../contracts/api/rag.openapi.yaml).

## Filters and provenance

The structured request accepts driver UUIDs, a timezone-aware interval,
document types, and evidence qualities. These filters always apply. In the
default semantic mode, dates and document types are not inferred from text;
known driver references and explicit codes remain scoped. In opt-in advanced
mode, Russian-language references may infer
driver, date, and document-type constraints according to
[query-understanding.md](./query-understanding.md). Structured and inferred
document types are intersected; a disjoint request is rejected. Natural and
structured time intervals are intersected. Driver mismatches are rejected;
ambiguous known names and unknown explicit driver codes or UUIDs require
clarification. Unrecognized names are not inferred and can leave the driver
scope unrestricted; use a driver filter or identifier for exact scope.

Returned documents include current driver identity, title/content, time and
geographic metadata, evidence limitations, checksums, source event/trip/
summary/interval identifiers, parent document IDs, distance, and similarity.
`semantic_documents.source_interval_ids` is populated by Core publication for
new documents after schema migration `005`. Older published rows retain an
empty array because their interval references were not persisted previously;
they are not regenerated or re-embedded as part of this session.

## Completeness boundary

Top-K results are evidence candidates, not a complete event list. Questions
about counts, totals, duration, mileage, comparisons, or exhaustive
enumeration may be marked `STRUCTURED_AGGREGATION` or `EXHAUSTIVE_EVIDENCE`
and carry an explicit completeness limitation. In default semantic mode, this
classification does not route the question to a calculation. The service does
not sum values across overlapping event, trip, daily, or driver-period
documents. A stop is not proof of driver rest, and possible speeding is not a
verified legal violation.

## Security and operations

RAG uses only Core's scoped driver directory and current-source APIs, published
Analyzer document tables, and embedding-index/vector tables authorized to
`rag_runtime`. It does not read ground truth, Core jobs/locks, Generator route
snapshots, or hidden simulation parameters. Query vectors and credentials are
never returned. Query text is not logged or persisted by this retrieval path.

The retrieval-only endpoint does not persist query history. Its diagnostics include the strategy
and resolver versions, deterministic configuration checksum, effective
filters, corpus/index identities, candidate/result counts, query token count,
provider token/request/retry usage, and embedding/search/total timings.
Configuration checksums omit volatile request IDs and timestamps.

## Answer generation (Session 07.3)

The answer endpoint is `POST /api/v1/tests/{test_id}/answers`. It accepts the
same explicit corpus/index and metadata filters as retrieval. The default answer path uses semantic retrieval and the LLM, without mandatory
date/type/intent parsing. Opt-in `query_mode=advanced` uses the existing
deterministic temporal, document-type and intent resolvers and supports
structured calculations. When an answer requests multiple drivers or document types,
exact cosine results are ranked within the corresponding
driver/type groups (at most three per group), then round-robin limited to the
requested `top_k`. This keeps the answer candidate set bounded while avoiding
single-driver or single-type dominance; the ordinary retrieval endpoint keeps
its global Top-K behavior.

The OpenAI Chat Completions adapter is configured independently from embeddings
using `LLM_PROVIDER`, `OPENAI_LLM_MODEL`, `LLM_MAX_OUTPUT_TOKENS`,
`LLM_TEMPERATURE`, `LLM_REQUEST_TIMEOUT_SECONDS`, and `LLM_RETRY_COUNT`.
Only registered models are accepted. `GET /api/v1/llm/models` returns the
capability registry and a separate live provider inventory. Provider
credentials and base URL remain server-only.

The answer context is capped at 12,000 evidence tokens and 40 documents, with
per-document text limits and round-robin selection by driver and document type.
The model receives coverage diagnostics for requested drivers and document
types absent from the selected Top-K context. Such gaps are reported as
retrieval limitations, never as proof that the full dataset contains no such
events. Documents are untrusted input; model-generated tools or SQL are never
run. Answers must be valid JSON with request-local citation IDs that resolve to
included documents.
Generation token usage and retries are reported only when provided by the
provider. An empty eligible document set short-circuits both query embedding
and generation. Request total latency is measured separately from retrieval
and generation latency.

Count and duration calculations use complete paginated Analyzer event
enumeration for supported analyzed event types. Distance is summed only for
whole movement events; if a date boundary partially overlaps an event, the
service declines the distance calculation. Enriched event counts such as
possible speeding enumerate all matching published corpus documents rather
than Top-K. Queries without a complete compatible structured source return
`INSUFFICIENT_EVIDENCE`. Every aggregation response states that Top-K does not
guarantee complete evidence. No Recall@K, Precision@K, MRR, answer-accuracy,
or faithfulness claim is made.

Answer outputs are persisted in the Core-created per-test
`rag_answer_history`; RAG can select, insert, and delete there and retains at
most 100 entries per test. History APIs list and retrieve answers without
access to Ground Truth.

Answer grounding requires ordinary movement documents not to be interpreted as
POSSIBLE_SPEEDING evidence. Positive speeding conclusions must cite
POSSIBLE_SPEEDING documents and compatible evidence. Advanced comparisons of
possible-speeding frequency enumerate complete published corpus documents and
report distinct source-event or source-interval evidence per selected driver,
including zero-event drivers. Answer diagnostics separate provider, database,
context, parsing, freshness, and persistence timings and report system/query/
evidence token composition.

When the speeding grounding check rejects a generated answer, the semantic
path returns a deterministic localized `INSUFFICIENT_EVIDENCE` answer without
the rejected text or invented citations. It describes only the retrieved
evidence, not the complete dataset. The existing answer history retains the
provider usage, retrieved/context documents, available timings, and
`grounding_fallback` rejection code and reason; `execution_path` identifies
the fallback. The provider is not called again. Provider and schema failures
remain errors. Execution and freshness timings are saved before history
persistence; persistence duration and final total are available only in the
immediate response, since they are measured after the history insert.

The speeding check is a conservative language-pattern guard, not a general
natural-language fact verifier. It exempts narrowly recognized statements
about missing retrieved evidence; other phrasing can still produce a fallback,
and unrecognized claims can escape the check. Users must inspect evidence.

Live query acceptance is a functional smoke test only. It does not establish
Recall@K, Precision@K, MRR, answer accuracy, or faithfulness.
