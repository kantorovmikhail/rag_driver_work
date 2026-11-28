# RAG Retrieval and Embedding Service

Session 07.1 implements explicit embedding ingestion for current, published
Analyzer corpora. Session 07.2 adds synchronous exact-cosine retrieval over an
explicitly selected compatible READY index. The service uses Core and Analyzer
freshness APIs, a restricted PostgreSQL/pgvector login, deterministic query
understanding, and the server-configured OpenAI embedding provider.

The RAG image prepares the `cl100k_base` and `o200k_base` tiktoken 0.8.0
dictionaries during its build in `/usr/local/share/tiktoken-cache`.
Tiktoken verifies its pinned SHA-256 hashes, and the image build checks that
both encodings initialize without network access. Building the image requires
access to the public dictionary URLs; runtime tokenization does not. When
adding supported models or changing tiktoken, update and verify the encodings
in the image build.

See [embedding integration](../../docs/embedding-integration.md),
[vector storage](../../docs/vector-storage.md), and the
[semantic retrieval](../../docs/semantic-retrieval.md),
[query understanding](../../docs/query-understanding.md), and the
[RAG OpenAPI contract](../../contracts/api/rag.openapi.yaml).

Prompt augmentation, LLM calls, and Evaluation are not implemented. The RAG
runtime must never read `ground_truth_events` or ground-truth APIs.
