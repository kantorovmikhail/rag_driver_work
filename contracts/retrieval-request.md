# RAG Retrieval Request Contract (Session 07.2)

The machine-readable contract is in
[api/rag.openapi.yaml](./api/rag.openapi.yaml).

## Request

`POST /api/v1/tests/{test_id}/retrieval/search` requires:

- `query`: nonblank text, at most 4,000 characters and 8,191 local tokenizer
  tokens.
- `corpus_id`: explicitly selected current published Analyzer corpus UUID.
- `embedding_index_id`: explicitly selected compatible READY index UUID.

Optional fields:

- `top_k`: integer 1–100, default 10.
- `driver_ids`: 1–20 UUIDs from that test's Core driver directory.
- `time_range`: timezone-aware ISO 8601 `start_at` and/or `end_at`.
- `document_types`: supported typed semantic document categories.
- `evidence_qualities`: `HIGH`, `MEDIUM`, `LOW`, `UNKNOWN`.
- `reference_timestamp`: timezone-aware ISO 8601 timestamp for relative-date
  interpretation; defaults to current UTC time.
- `query_mode`: `semantic` (default) or `advanced`. Advanced mode enables
  deterministic natural-language date and document-type interpretation and,
  for answers, supported structured calculations.

In semantic mode, only explicit date, document-type and reliability filters
restrict retrieval. Both modes resolve known directory names and explicit UUIDs
and codes; unknown UUIDs or codes, ambiguous matches and conflicting explicit
driver IDs require clarification. Unknown names are not inferred as driver
references and can leave the scope unrestricted; select the driver by UUID in
the filter when an exact scope is required. Neither mode silently replaces an
invalid explicit driver filter.

The server controls credentials and provider endpoint. Query vectors are not
accepted from clients, cached persistently, or returned.

Example:

```json
{
  "query": "Где останавливался водитель DR-001 5 января 2026 года?",
  "corpus_id": "d2a97d90-a790-5236-b186-60623fbde0f8",
  "embedding_index_id": "9b24d686-dee0-5fed-a1dd-1d19221772c1",
  "top_k": 10,
  "document_types": ["STOP_EVENT"],
  "evidence_qualities": ["HIGH", "MEDIUM"]
}
```

Example IDs illustrate the format only; clients must discover current IDs from
the API, not hardcode historical values.

## Response and errors

Successful responses contain `outcome=COMPLETED`, request and source/index
identities, retrieval configuration checksum, effective filters, driver/date/
type interpretation, provider usage, timings, eligible/result counts,
completeness caveats, and ranked documents. Each result includes source
references, parent IDs, provenance/checksum metadata, cosine distance, and
`cosine_similarity = 1 - cosine_distance`.

`409 CLARIFICATION_REQUIRED` is returned for ambiguous or detected unknown
driver references. Unsupported temporal phrases require clarification in
advanced mode; semantic mode does not infer a date filter. Stale/unpublished
corpora, non-READY indexes, and incompatible index configurations also return
409 with explicit error codes. Invalid request/filter values return 422;
missing selection IDs return 404; provider failures return 502 or 503. An
empty eligible metadata set is a successful response with no documents and
zero query-embedding provider requests.
