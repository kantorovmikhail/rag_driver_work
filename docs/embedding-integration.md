# Embedding Integration (Session 07.1)

The RAG service explicitly ingests a current, published Analyzer semantic
corpus. It fetches operational job state and freshness metadata through Core
and Analyzer REST APIs, then reads only published corpus documents through a
restricted PostgreSQL login. Core owns all schema migrations, job/lease state,
run metadata, and the final atomic index publication.

## Provider and protected configuration

OpenAI embeddings use the configured model (default `text-embedding-3-small`)
and dimensions. API requests may select only `model_id` and
`requested_dimensions`; endpoint, credential, policy, and resource limits are
server-controlled. The provider endpoint must be HTTPS. `OPENAI_API_KEY` is a
server environment secret and is never part of a job payload, effective
configuration, API response, or log. Model discovery is a separate explicit
operation; local configuration validation makes no external API request.

Install a private API key only in the local `.env` if you choose to incur
OpenAI API billing. A ChatGPT subscription does not provide API credits. No
key is required for local validation, health checks, UI access, or unit tests;
without one, ingestion endpoints return `CREDENTIALS_NOT_CONFIGURED`. Never
paste credentials into issue/chat text or commit `.env`.

## Input and batching

The `content-only` input policy version `1.0.0` embeds exactly the semantic
document `content` field; metadata, ground-truth data, and derived prompts are
excluded. `cl100k_base` token counts are local estimates. Inputs are sorted by
document UUID and divided by configured document/token budgets. Oversized
individual documents fail with explicit errors; text is never silently
truncated. Corpus-wide totals are counted for diagnostics but are not
subject to a total-corpus token limit. Provider batches preserve response
indexes and validate model, dimensions, numeric finiteness, and nonzero vectors.

`EMBEDDING_MAX_DOCUMENTS` sets the server-controlled collection limit,
defaulting to 10,000 (allowed range: 1–10,000). The Embeddings page displays
the effective value and disables ingestion when the published count exceeds it.
Core independently verifies the actual count against the RAG-provided
configuration. The per-document and batch token budgets remain enforced;
estimated corpus tokens are not an authoritative substitute for ingestion-time
tokenization. Large corpora are divided by existing document-count and
batch-budget mechanisms.

Retries are bounded and apply only to transient network, timeout, server, and
rate-limit errors. Quota, credentials, permissions, model, input, and malformed
response errors fail without retry. Progress records provider-reported token
usage only when supplied, separately from local token counts.

## Lifecycle and history

An ingestion run is a Core job with lease heartbeat, cancellation checks at
batch boundaries, immutable source/configuration checksums, and terminal
failure details. Vectors are written in per-batch transactions. Core publishes
the index only after revalidating the lease, cancellation, test revision,
driver-identity snapshot, published corpus association, source documents,
vector count, and dimensions. Failed or cancelled runs never publish a READY
index. Prior runs and indexes remain available with freshness status.

See the [RAG API contract](../contracts/api/rag.openapi.yaml),
[embedding schemas](../contracts/schemas/embedding-run.schema.json), the
[database contract](../contracts/database/test-schema.md),
[vector storage](./vector-storage.md), and
[semantic retrieval and answers](./semantic-retrieval.md). Answer generation
uses the separately configured provider and does not alter embedding settings.
