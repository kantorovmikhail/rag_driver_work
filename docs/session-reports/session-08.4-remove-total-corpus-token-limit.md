# Session 08.4 — Remove Total Corpus Embedding Token Limit

## Резюме

Удалено application-level ограничение на суммарное число токенов embedding
corpus. Корпус с 443425 local tokens теперь не отклоняется только из-за
общего объема. Существующая batch-механика продолжает делить документы по
лимитам provider-request и количеству документов в batch.

Ни одно OpenAI ingestion или embedding действие не запускалось.

## Удалённые параметры

- `EMBEDDING_MAX_TOTAL_TOKENS`
- `embedding_max_total_tokens`
- `max_total_tokens` в RAG configuration и API payload
- соответствующая RAG UI/API техническая настройка
- Core-side validation and range for `max_total_tokens`
- Docker Compose environment variable
- `.env.example` setting
- OpenAPI and JSON schema fields

## Изменённые файлы

- `components/rag/embeddings/configuration.py`
- `components/rag/embeddings/batching.py`
- `components/rag/app/worker.py`
- `components/rag/config.py`
- `components/rag/app/main.py`
- `components/core/app/services.py`
- `components/rag/tests/test_embeddings.py`
- `components/core/tests/test_unit.py`
- `contracts/api/rag.openapi.yaml`
- `contracts/schemas/embedding-configuration.schema.json`
- `docker-compose.yml`
- `.env.example`
- `docs/embedding-integration.md`

## Удалённая validation логика

Removed checks that compared:

- local corpus token count with `configuration.max_total_tokens`;
- tokenized corpus total with the RAG server's 250000 token budget;
- per-request configuration allowlist and range for `max_total_tokens`.

Corpus token counting remains for:

- local diagnostics;
- progress and run metrics;
- estimated/provider usage reporting.

The local worker still reports `local_tokens` and the analyzer-estimated
corpus count without a corpus-wide rejection gate.

## Сохранённые safety limits

- maximum tokens per individual document;
- maximum tokens per provider request;
- maximum documents per batch;
- maximum 10000 documents per corpus;
- provider timeout;
- bounded retry policy;
- cancellation checks;
- heartbeat/progress reporting;
- embedding cache;
- atomic index publication;
- existing RAG worker and job concurrency limits.

## Автоматизированные тесты

RAG focused tests:

- 32 passed.
- Covered oversized individual documents, 250000+ total tokens,
  exact 443425-token corpus acceptance, batching and document limits.

Core suite:

- 12 passed;
- 8 skipped due environment/integration availability.

Complete RAG suite:

- 96 passed.
- 1 warning.

No paid provider was used.

## Docker

Rebuilt only:

- Core;
- RAG.

Verified Core and RAG ready. All six `rag-track-rag` services are running and
healthy:

- Core;
- Generator;
- Analyzer;
- RAG;
- PostgreSQL;
- Valhalla routing.

Rebuilt image IDs:

- Core: `sha256:d8d2ae949fbe68f4ea566dec96ad3e194c45586ef757bb7d79cef77722ddcf0c`
- RAG: `sha256:582dd42fbb3666c69924fb67efa97479901bd10664fcfe103509adb9be8f183d`

No named volume or dataset was deleted. Existing corpora, failed-run history,
embedding cache, and historical indexes remain unchanged.

## Eligibility corpus

The 1404-document corpus was inspected read-only:

- test:
  `cbd08865-aac8-45b9-9b36-c53d6adc4b96`
- corpus:
  `295a6b54-9632-51e3-a1c7-44d2f21f6f16`
- status: `PUBLISHED`
- freshness: current
- documents: 1404
- strategy: `hierarchical-enriched` 1.0.0
- document limit: 10000

The RAG HTML action `Create vector index` is enabled for this corpus. The
1404-document corpus is eligible for ingestion. No embedding run was started.
