# Session 07.1 — Embedding Ingestion Foundation

## Scope delivered

- Added the Core-managed per-test embedding index, run, vector, and cache
  tables, plus restricted `rag_runtime` grants. Core owns run/index lifecycle
  state and lease-fenced READY publication.
- Added the RAG service, protected OpenAI embedding configuration, capability-
  checked model registry, bounded retry/error handling, content-only input
  construction, local token limits, batching, cache reuse, progress, and
  cancellation.
- Added RAG REST/OpenAPI contracts, JSON schemas, a minimal server-rendered
  corpus/run/index dashboard, and navigation from Core, Generator, and
  Analyzer. Per-request configuration is limited to model and dimensions; the
  provider endpoint and credentials are server-controlled.
- Added database ownership, vector storage, provider, retrieval-input,
  deployment, architecture, acceptance, and implementation-plan documentation.
- Retrieval, prompt/context assembly, LLM calls, generation, and Evaluation
  remain out of scope.

## Validation

| Check | Result |
|---|---|
| RAG tests | 20 passed |
| Core tests | 12 passed; 8 skipped because `TEST_DATABASE_URL` was not set |
| Core focused regression tests | 11 passed after the live-publication SQL fix |
| Analyzer tests | 61 passed |
| Generator tests | 58 passed; 1 skipped |
| Python compile and Compose configuration | Passed |
| RAG/Core OpenAPI validation and runtime route comparison | Passed |
| Embedding JSON Schema meta-validation | Passed for all three schemas |
| Compose service readiness | Core, Generator, Analyzer, RAG, PostgreSQL, and routing healthy |
| RAG PostgreSQL login | Connected as `rag_runtime`; pgvector 0.8.7 |
| RAG role privileges | Can read published documents and write vectors/cache; cannot SELECT ground truth/Core jobs or UPDATE run/index metadata |
| Vector persistence smoke | Inserted a test vector/cache row as `rag_runtime`; cosine distance was `0`, dimensions `3`; transaction rolled back |
| UI HTTP render | Dashboard rendered for a selected test; no browser-based visual/accessibility review performed |

Test output includes a third-party Starlette `TestClient` deprecation warning
for an AnyIO portal alias.

## Current published demo corpora

All four demo tests are READY at dataset revision 1. Corpus checksums below
are the current Analyzer-published checksums observed during this session.

| Test | Test ID | Corpus ID | Documents | Corpus checksum |
|---|---|---|---:|---|
| Baseline | `e2077e75-6a2d-44d9-b469-e4a24f956fad` | `d2a97d90-a790-5236-b186-60623fbde0f8` | 6 | `abd75c541c366eab44803ac9143aa18825b067ba74bd03da801a21da9c275571` |
| GPS Failures | `13b04aa9-3c9f-4310-b6c2-5f8e94bbee5a` | `326c75e7-5b8a-5f91-979b-e1bee72ae5a8` | 184 | `5205fe82499948869f080afdd22c75c7a4688bcee87c657cc04ff95af12d3b16` |
| Mixed | `3844e05d-79bd-4a8e-bacc-797fbf48af15` | `dd997187-6f76-58dc-ab46-d361b2570da1` | 491 | `cd906d4af247a247df6aaddb5031b87affaaebdb73ac94846a0e361120763cf9` |
| Speeding | `cdca4cb8-0dbe-4ce5-888b-a2c4ba4635d6` | `f976eb69-3d0b-5ecb-b4f4-e31cf35e9428` | 95 | `38dca7bb65bae6f2ad6e45740ac737f5ab42e8f78d95e800a54ae13f64deccb2` |

RAG deduplicates corpora shared by multiple published Analyzer runs; the
Baseline corpus appears once in the RAG API.

## Live OpenAI acceptance — 2026-11-26

The local `.env` had mode `0600`. Credential checks reported only whether a
non-empty `OPENAI_API_KEY` was configured in `.env` and present in the RAG
container; its value was never printed, logged, or recorded here. OpenAI model
discovery succeeded twice and reported these accessible embedding models:
`text-embedding-3-small`, `text-embedding-3-large`, and
`text-embedding-ada-002`.

A standalone live Cyrillic probe used `text-embedding-3-small` with 1536
dimensions. It returned a nonzero 1536-component vector, reported 22 provider
prompt tokens, and took 3.1 seconds. Vector values were not printed.

All four ingestion requests used the server defaults and configured
`text-embedding-3-small`/1536 dimensions. No token, document, or batch limits
were raised: per-corpus limits were 1000 documents and 250,000 local tokens,
per-document limit 8191 tokens, and per-request batch limit 24,000 tokens.
Each run completed within those limits.

| Test | Corpus ID | Embedding index ID | Successful run ID | Documents / vectors | Dimensions | Embedding API requests | Provider tokens | Cache reuse | Run duration (s) |
|---|---|---|---|---:|---:|---:|---:|---:|---:|
| DEMO_Baseline | `d2a97d90-a790-5236-b186-60623fbde0f8` | `9b24d686-dee0-5fed-a1dd-1d19221772c1` | `f8b97026-652d-447b-b86b-51e642aff727` | 6 / 6 | 1536 | 1 | 433 | 0 | 6.961 |
| DEMO_GPS_Failures | `326c75e7-5b8a-5f91-979b-e1bee72ae5a8` | `ec8a8d3d-82a3-59d0-b4b7-a4fc200bc68f` | `b9f7def5-5b70-400b-8a9d-5160f9da3fb9` | 184 / 184 | 1536 | 3 | 13,056 | 0 | 6.051 |
| DEMO_Speeding | `f976eb69-3d0b-5ecb-b4f4-e31cf35e9428` | `a0d69bbe-3eec-5d30-8d6c-85abadf78a27` | `0a0fe386-b67c-41f6-9443-03cd7220c3ce` | 95 / 95 | 1536 | 2 | 6,596 | 0 | 3.836 |
| DEMO_Mixed | `dd997187-6f76-58dc-ab46-d361b2570da1` | `9c334820-4953-5bbb-86c1-db729d7b6ad2` | `2e5819a4-f9bd-49c0-89f7-befa28fd62ef` | 491 / 491 | 1536 | 8 | 35,342 | 0 | 12.419 |

The four successful corpus runs used 14 embedding API requests and reported
55,427 provider tokens. A byte-identical repeat of the Baseline request
completed as a compatible-index reuse: run
`ae2c955e-159d-42c5-a858-e630199f4de5`, the same index, 6/6 vectors reused,
0 provider requests/tokens, and 0.000 seconds recorded run duration (0.763
seconds HTTP wall time).

The first Baseline request, run `1e9f7ec7-958d-48e6-89dd-6474af6da523`, made
one embedding request (433 provider tokens) and persisted all six vectors, but
Core rejected atomic publication. Core's publish query joined
`embedding_runs`, `embedding_indexes`, and `document_corpora` with an ambiguous
`USING (corpus_id)`, resulting in a PostgreSQL `AmbiguousColumn` error. The
Core join was corrected to explicitly match `document_corpora.corpus_id` to
`embedding_runs.corpus_id`. The focused Core unit tests passed (11 passed),
then the project was recreated and the Baseline run completed and published.
The initial failed run remains in run history. This adds one failed-attempt
embedding request and 433 provider tokens to the usage above; across that
attempt and the successful corpus runs, ingestion used 15 embedding requests
and 55,860 provider tokens. Including the standalone Cyrillic probe, embedding
requests totalled 16 and provider-reported prompt usage totalled 55,882
tokens. The two successful model-discovery calls are separate and have no
embedding-token usage.

Final verification through the RAG API and PostgreSQL confirmed one current
compatible `READY` index for each corpus, with every published document
having exactly one vector whose dimensions and source content checksum match:
776 documents, 776 vectors, zero documents with missing/duplicate vectors.
Each of the four successful corpus-ingestion jobs completed and each index has
`publication_status=PUBLISHED`.
Actual pgvector cosine-distance queries returned self-distance `0` and these
sample pair distances:

| Test | Self distance | Pair cosine distance |
|---|---:|---:|
| DEMO_Baseline | 0 | 0.165507 |
| DEMO_GPS_Failures | 0 | 0.390253 |
| DEMO_Speeding | 0 | 0.186121 |
| DEMO_Mixed | 0 | 0.411848 |

The Compose project was safely recreated twice after confirming no active
jobs or unexpired leases, checking configured port ownership, and verifying
container/workspace labels. Only `rag-track-rag` was stopped; all named
volumes were preserved. After acceptance, all six services were healthy and
there were no active jobs or unexpired leases. Existing test datasets,
revision-1 Analyzer results, published corpora, and historical artifacts were
preserved; acceptance added RAG run/index/vector/cache records and the
corresponding Core job history only.

## Assumptions and remaining acceptance

- Any current, published Analyzer corpus may be explicitly selected for
  ingestion; ingestion is not automatic and does not require the active-corpus
  pointer to match.
- Visual and accessibility acceptance of the dashboard remains for the user.
- Session 07.2 retrieval and later LLM integration were not started.
