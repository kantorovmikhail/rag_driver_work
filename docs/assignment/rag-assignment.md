# GPS Track RAG Assistant: assignment report

## Idea and value

This educational prototype lets a fleet analyst ask natural-language questions
about **synthetic** truck GPS histories. It can expose movement, stops, trips
and geographic context without requiring the user to query GPS tables. The
answer is grounded in published analytical evidence and includes citations or
an explicit evidence limitation. It is an exploratory assistant, not a
regulatory audit, real-time monitoring system or proof of driver compliance.

## Architecture and ownership

```mermaid
flowchart LR
    UI[Web UI] --> Core[Core: tests and jobs]
    UI --> Gen[Generator UI and API]
    UI --> Analyzer[Analyzer UI and API]
    UI --> RAG[RAG UI and API]
    Core --> DB[(PostgreSQL / pgvector)]
    Gen --> Core
    Gen --> Valhalla[Valhalla / OSM]
    Gen --> DB
    Analyzer --> Core
    Analyzer --> DB
    Analyzer --> Valhalla
    RAG --> Core
    RAG --> Analyzer
    RAG --> DB
    RAG --> Emb[OpenAI embedding provider]
    RAG --> LLM[OpenAI LLM provider]
```

Core owns the control plane and lifecycle; Generator owns synthetic
observations and simulation-only ground truth; Analyzer consumes observations
and owns derived events and semantic corpora; RAG consumes published evidence
and manages vector indexes and answers. Neither Analyzer nor RAG is granted
ground-truth access. PostgreSQL stores revision-bound data and pgvector
embeddings. Valhalla uses OpenStreetMap data for routes and optional geographic
enrichment. Provider calls leave the local deployment and incur costs.
See [architecture](../architecture.md) and
[component boundaries](../component-boundaries.md).

## Data and analytical evidence

Generator follows route geometry and writes timestamped GPS observations.
Analyzer constructs intervals, identifies movement and stops, infers trips and
summaries, and may match observations to roads and settlements. Unreliable
displacement is excluded from reliable movement distance and speed and counted
as unknown/unreliable time rather than silently bridged. A stop is not proven
rest; GPS displacement is not necessarily road distance. Timestamps are UTC;
durations, distance and speed use explicit units.

The currently inspected FINAL_DEMO revision 1 has 113,654 raw observations and
113,644 usable intervals for 10 drivers. Its published
`hierarchical-enriched 1.0.0` corpus contains 1,404 documents: 422 movement
segments, 410 stops, 349 city-proximity events, 15 city visits, 116 trips, 82
daily summaries and 10 driver-period summaries. It has no
`POSSIBLE_SPEEDING` documents. The compatible READY index has 1,404 vectors.
These are a local snapshot, not data bundled in a fresh checkout.

## Chunking and document design

Analyzer supports `hierarchical-baseline 1.0.0` and
`hierarchical-enriched 1.0.0`. Both use meaningful analytical units, rather
than arbitrary fixed text windows: movement and stop events, geographic
evidence, trips, daily and driver-period summaries. Enriched documents can
include additional measured speeds, geographic context and limitations.
Structured metadata carries identifiers, type, time range, source references,
quality and other filterable fields alongside the text. Text is used for
embedding; metadata supports filtering, provenance and citations. See
[semantic chunking](../semantic-chunking.md). No retrieval-quality improvement
is claimed without a controlled evaluation.

Actual published baseline example from the prior
[Session 08.2 report](../session-reports/session-08.2-semantic-chunk-improvement.md):

> Driver DR-003 — Тимур Абдрахманов travelled an estimated 152.2 km over 130 minutes on 2026-01-04 (from 2026-01-04T19:01:00+00:00 through 2026-01-04T21:11:00+00:00).

Actual FINAL_DEMO enriched `TRIP_SUMMARY`, document
`049bd2ec-da7d-5727-bb4e-976589bf5f3d`:

> Inferred trip for driver DR-001 — Максим Попов, from 2026-01-04T19:01:00+00:00 to 2026-01-05T03:40:00+00:00. Estimated movement distance: 542.09 km. Observed movement duration: 7.28 hours. Observed stop duration: 1.37 hours. Observation-gap duration: 0.00 hours. Aggregates reconcile observed GPS intervals; overlapping movement events are not added again. Observed stops are not verified rest, and absence of speeding evidence is not proof of compliance.

The examples come from different datasets/strategies and are illustrative, not
a controlled comparison. Identifiers and names belong to synthetic data.

## Ingestion and question answering

```mermaid
flowchart LR
    GPS[GPS observations] --> Events[Analytical events and summaries]
    Events --> Docs[Semantic documents]
    Docs --> Embeddings[Document embeddings]
    Embeddings --> VDB[(PostgreSQL / pgvector)]
    Q[Question] --> QE[Query embedding]
    QE --> Search[Filtered exact cosine retrieval]
    VDB --> Search
    Search --> Context[Budgeted context and citations]
    Context --> LLM[LLM]
    LLM --> Validate[Grounding validation]
    Validate --> Answer[Answer or safe evidence limitation]
    Q --> Structured[Supported deterministic aggregation]
    Docs --> Structured
    Events --> Structured
    Structured --> Answer
```

Ingestion is explicit. It locally counts tokens, enforces document, batch and
document-count limits, uses bounded provider retries, reuses cached
embeddings, reports progress and permits cancellation. Publication is fenced
and atomic. The inspected run used `text-embedding-3-small`, 1,536 dimensions,
and 443,425 locally counted tokens; provider usage also reported 443,425. The
Analyzer estimate was 300,951, a different measurement. There is no
application-level total-corpus-token ceiling; bounded batches remain.

Semantic mode embeds the question, searches the selected compatible index by
exact cosine distance with optional metadata filters, constructs a bounded
context with `D` citations, calls the configured LLM and validates the result.
Unsupported claims are not displayed: the fallback explains insufficient
retrieved evidence without claiming complete dataset coverage. Diagnostics
retain provider usage, retrieved/context documents, timings and rejection
reason. Provider failures remain distinct from evidence limitations.
Supported advanced questions may instead aggregate complete matching published
events/documents deterministically; the empty speeding comparison can be
answered without query embedding, vector search or an LLM request. Neither
path proves compliance.

### Representative implementation excerpts

These are excerpts from the linked implementation; explanatory comments were
added for this report, and surrounding code is omitted.

**Semantic document generation** — [semantic.py](../../components/analyzer/engine/semantic.py)
creates an event document using the selected strategy, identity and source
provenance:

```python
revision = snapshot.dataset_revision
# Build one evidence document for each analyzed event.
base_documents = [
    _event_document(
        event,
        identity_by_id.get(event.driver_id),
        snapshot,
        revision,
        manifest.input_observations_checksum,
        manifest.analysis_config_hash,
        manifest.semantic_result_checksum,
        snapshot.test_environment_id,
        strategy,
        geography,
        result,
    )
    for event in result.events
]
```

**Embedding client** — [openai_provider.py](../../components/rag/embeddings/openai_provider.py)
passes the configured model and optional dimensions to the provider, with
bounded retries:

```python
model = self.configuration.model_id
kwargs: dict[str, Any] = {"input": list(texts), "model": model}
if SUPPORTED_EMBEDDING_MODELS[model]["custom_dimensions"]:
    kwargs["dimensions"] = self.configuration.requested_dimensions
attempts = 0
while True:
    try:
        # Submit the batch; later code validates the response.
        response = self._client.embeddings.create(**kwargs)
        break
    except Exception as error:
        provider_error = self._safe_provider_error(error)
        if not provider_error.retryable or attempts >= self.configuration.retry_count:
            raise provider_error from error
        delay = provider_error.retry_after_seconds
        if delay is None:
            delay = min(8.0, 0.5 * (2**attempts)) + self._random_value() * 0.25
        self._sleep(delay)
        attempts += 1
```

**Embedding batching** — [batching.py](../../components/rag/embeddings/batching.py)
rejects an oversized individual request input and splits on both limits:

```python
for document in documents:
    if document.token_count > configuration.max_batch_tokens:
        raise InputLimitError(
            f"Document {document.document_id} exceeds the configured batch token budget."
        )
    # Flush before exceeding either the count or token budget.
    if current and (
        len(current) >= configuration.batch_size
        or current_tokens + document.token_count > configuration.max_batch_tokens
    ):
        batches.append(EmbeddingBatch(tuple(current), current_tokens))
        current, current_tokens = [], 0
    current.append(document)
    current_tokens += document.token_count
if current:
    batches.append(EmbeddingBatch(tuple(current), current_tokens))
return batches
```

**Vector similarity retrieval** — [repository.py](../../components/rag/vector_store/repository.py)
joins the selected index with its source documents and ranks the filtered
results with pgvector cosine distance:

```python
# The filter conditions are constructed before this query.
statement = _retrieval_statement(f'''
    SELECT sd.document_id,sd.document_type,sd.event_type,sd.driver_id,
           sd.driver_display_name,sd.driver_code,sd.title,sd.content,sd.language,
           sd.started_at,sd.ended_at,sd.local_date,sd.geographic_names,
           sd.road_references,sd.evidence_quality,sd.content_checksum,
           sd.source_event_ids,sd.source_trip_ids,sd.source_summary_ids,
           sd.source_interval_ids,sd.parent_document_ids,sd.metadata,
           de.embedding <=> CAST(:query_vector AS vector) AS cosine_distance
    FROM "{schema}".semantic_documents AS sd
    JOIN "{schema}".document_embeddings AS de
      ON de.document_id=sd.document_id
     AND de.corpus_id=sd.corpus_id
     AND de.embedding_index_id=:index_id
    WHERE {' AND '.join(conditions)}
    ORDER BY de.embedding <=> CAST(:query_vector AS vector) ASC,
             sd.document_id ASC
    LIMIT :top_k
''', expanding)
```

**Context construction** — [context.py](../../components/rag/app/context.py)
selects permitted fields, assigns citation IDs and applies the token budget:

```python
for row in ordered[:MAX_EVIDENCE_ITEMS]:
    # Restrict fields and bound evidence text before serialization.
    safe_row = {
        key: row.get(key)
        for key in _CONTEXT_FIELDS
        if row.get(key) is not None
    }
    content = safe_row.get("content")
    if isinstance(content, str):
        safe_row["content"] = content[:MAX_EVIDENCE_TEXT_CHARS]
    safe_row["citation_id"] = f"D{len(selected) + 1}"
    content = safe_row.get("content")
    if isinstance(content, str):
        evidence_content_tokens += len(encoding.encode(content))
    candidate = [*selected, safe_row]
    encoded = json.dumps(
        {"question": query, "evidence": candidate},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    prompt_payload_tokens = len(encoding.encode(encoded))
```

The subsequent code excludes candidates that exceed the budget.

**LLM client** — [openai_provider.py](../../components/rag/llm/openai_provider.py)
requests JSON when supported and bounds retries:

```python
kwargs: dict[str, Any] = {
    "model": model,
    "messages": list(messages),
    "max_completion_tokens": configuration.max_output_tokens,
}
if configuration.temperature is not None and capabilities["supports_temperature"]:
    kwargs["temperature"] = configuration.temperature
if capabilities["supports_json_object"]:
    kwargs["response_format"] = {"type": "json_object"}

retries = 0
while True:
    try:
        # Generate once unless a retryable provider error occurs.
        response = self._client.chat.completions.create(**kwargs)
        break
    except Exception as error:
        mapped = self._map_error(error)
        if not mapped.retryable or retries >= configuration.retry_count:
            raise mapped from error
        self._sleep(min(4.0, 0.4 * (2**retries)) + self._random_value() * 0.2)
        retries += 1
```

**Answer orchestration** — [answer.py](../../components/rag/app/answer.py)
selects semantic retrieval or a supported deterministic path:

```python
retrieval_started = time.perf_counter()
try:
    # Structured aggregation skips query embedding and vector search.
    retrieval = search_retrieval(
        test_id,
        payload,
        core=core,
        analyzer=analyzer,
        skip_vector_search=structured,
        per_driver_top_k=not structured,
    )
except RetrievalError:
    raise
retrieval_elapsed_ms = (time.perf_counter() - retrieval_started) * 1000

if structured:
    result = _answer_aggregation(request_id, payload, retrieval, analyzer, core)
elif retrieval["diagnostics"]["eligible_document_count"] == 0:
    result = _no_evidence_answer(request_id, payload, retrieval)
else:
    # This path builds context, calls the LLM and validates grounding.
    result = _answer_from_retrieved_documents(
        request_id,
        payload,
        retrieval,
        provider,
    )
```

The same function revalidates source freshness and persists answer history
before returning; the semantic helper validates citations and can produce a
deterministic insufficient-evidence fallback.

## Speeding diagnostic: local snapshot

All 10 recorded effective driver configurations set injected speeding
frequency to **0 per driving hour**; the otherwise configured magnitude was
10 km/h for 300–900 seconds. Simulation limits were urban 50, other road 70,
divided 80 and motorway 90 km/h. A zero injection frequency is not proof that
every observed interval complied with every OSM limit.

For the 422 movement segments, the distribution of **each segment's maximum
reliable interval speed** was: 2 below 40, 23 from 40 to below 60, 292 from 60
to below 80, and 105 at least 80 km/h; minimum 18.2, median 75.7, 90th
percentile 85.1, maximum 88.4 km/h. These are segment maxima, not a distribution
of all individual intervals.

Map-match coverage was 32.09% of eligible intervals; explicit OSM speed-limit
coverage was 64.19% of **matched** intervals. Among 422 movement documents,
339 mention explicit OSM limits. Counting documents mentioning each limit
(documents may mention several limits): 20: 3, 40: 22, 50: 34, 60: 118,
70: 31, 80: 53, 90: 24, 100: 48, 110: 214, 120: 30, 140: 179 km/h. These
are document mentions, not matched-interval or road distributions.

The detector requires usable, reliable matched intervals with an explicit OSM
limit, speed strictly above that limit plus 5 km/h, and at least two
consecutive qualifying intervals. The configuration and incomplete coverage
are consistent with zero detected events, but persisted results do not retain
the complete speed/limit pairing per interval; they cannot establish precisely
why no interval sequence qualified. Missing matches and OSM limitations mean
zero detected events is not proof of absence or legal compliance. See
[geography](../geographic-enrichment.md) and
[detector implementation](../../components/analyzer/engine/geography.py).

## Demonstration and measurements

The [video script](demo-video-script.md) walks through the ready corpus and
semantic mode. For example, ask “С какой скоростью двигался водитель DR-003?”
and inspect citations. If no suitable evidence is retrieved, show the stated
limitation instead of inventing an answer. “Кто из водителей чаще превышал
скорость?” is an optional deterministic example: complete matching published
evidence currently contains zero possible-speeding events, not proof of
compliance.

A historical semantic fallback for “Опиши случаи возможного превышения
скорости.” had the following owner-supplied direct UI execution diagnostics:

| Metric | Value |
|---|---:|
| Top-K / retrieved documents | 5 / 5 |
| Context tokens | 3,158 |
| Query embedding | 687.767 ms |
| Vector search | 23.875 ms |
| LLM request | 5,355.342 ms |
| Context construction | 13.130 ms |
| Answer total / backend total | 6,974.394 / 6,974.394 ms |
| LLM input / output tokens | 3,724 / 229 |

The answer/backend total comes from the owner's direct UI diagnostics, not the
persisted history snapshot; the saved retrieval timing is not the answer total.
These are representative measurements, not a controlled benchmark. A previous local deterministic
verification reported backend 1,073.836 ms and HTTP 1,106.009 ms, with no
embedding or LLM call
([Session 08.5.2](../session-reports/session-08.5.2-driver-resolution.md)).
These isolated historical observations are not a benchmark.

Session 09 ran focused RAG tests with mocked providers: 66 passed, one
deprecation warning. Earlier full-suite results, not rerun here, were RAG
120 passed ([08.5.3](../session-reports/session-08.5.3-offline-tokenizer.md)),
Analyzer 68 passed and Generator 59 passed / 1 skipped
([08.3](../session-reports/session-08.3-gps-data-integrity-fix.md)),
and Core 12 passed / 8 skipped
([08.4](../session-reports/session-08.4-remove-total-corpus-token-limit.md)).

## Limitations and future work

GPS and map matching are imperfect; sparse samples underestimate route
distance, explicit road limits can be absent or unsuitable for a truck, and
coverage is not accuracy. Semantic top-K retrieval does not exhaust the
dataset. Grounding and citations reduce unsupported claims but cannot prove
every LLM statement correct. The system uses synthetic data and has no
implemented Evaluation component or quantitative answer-quality benchmark.
Possible future work includes independent labeled evaluation, coverage
improvements, stronger geographic provenance and privacy/security review
before any real-world deployment. No such work is claimed as completed.
