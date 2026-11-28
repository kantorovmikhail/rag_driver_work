# Session 08.5 — Answer Accuracy and Performance

## 1. Executive summary

Проверены saved execution records для FINAL_DEMO и внесены минимальные
grounding/performance corrections. Корпус и embedding index не пересозданы,
новые платные запросы не выполнялись.

Confirmed root cause ошибочного speeding answer:

- question was processed in Semantic mode;
- no `POSSIBLE_SPEEDING` filter was inferred or applied;
- retrieved evidence consisted of 15 `MOVEMENT_SEGMENT` documents;
- system prompt did not yet explicitly prohibit comparing ordinary movement
  maxima with road limits or inferring speeding;
- LLM combined unrelated measurements and misattributed Максим Фёдоров
  measurement to Максим Попов.

The 85.2/84.9/85.0 km/h and 140 km/h measurements are not a
POSSIBLE_SPEEDING classification. They show maximum reliable movement
interval measurements below or unrelated to an appropriate speeding inference.

## 2. FINAL_DEMO corpus

Verified state:

| Item | Value |
|---|---|
| Test ID | `cbd08865-aac8-45b9-9b36-c53d6adc4b96` |
| Revision | 1 |
| Corpus ID | `295a6b54-9632-51e3-a1c7-44d2f21f6f16` |
| Documents | 1404 |
| Strategy | hierarchical-enriched 1.0.0 |
| POSSIBLE_SPEEDING documents | 0 |
| Corpus status | PUBLISHED/current |

No valid possible-speeding documents exist in the active corpus. This is
different from “none was retrieved”: no Analyzer-derived speeding documents
exist in the complete corpus.

Generic and truck-specific OSM limit handling was not modified. The corpus
movement chunks include generic OSM road limits. These limits do not establish
truck applicability and no movement chunk is a detected speeding event.

## 3. Saved incorrect answer

Saved answer ID:

`9ad61e55-8eb8-40b3-9f04-df5e005f9722`

Original query:

`Опиши случаи возможного превышения скорости.`

Effective saved filters:

- query mode: `semantic`;
- document types: none;
- drivers: none;
- date range: none;
- Top-K: 15 returned documents;
- eligible count: 1404;
- intent: `SEMANTIC_EVIDENCE_LOOKUP`.

Cited evidence:

| Citation | Driver | Document type | Measurement |
|---|---|---|---|
| D1 | Максим Попов | MOVEMENT_SEGMENT | 84.7 km/h maximum, 140 km/h road limits |
| D2 | Виктория Лебедев | MOVEMENT_SEGMENT | 75.7 km/h maximum |
| D3 | Максим Фёдоров | MOVEMENT_SEGMENT | 84.9 km/h maximum, 140 km/h road limits |
| D5 | Виктория Лебедев | MOVEMENT_SEGMENT | 85.0 km/h maximum, 140 km/h road limits |
| D7 | Максим Попов | MOVEMENT_SEGMENT | 85.2 km/h maximum, 140 km/h road limits |

The cited movement documents do not contain a POSSIBLE_SPEEDING classification.
D3 is Максим Фёдоров, not Максим Попов. D5 and D7 are different drivers and
segments. A 140 km/h limit below 85 km/h is not evidence of speeding.

Root-cause conclusion:

- factual defect in LLM interpretation;
- missing grounding constraint;
- missing event-type filter in Semantic mode;
- 85.2/84.9/85.0 values misinterpreted as possible violations;
- no document-content detector defect is indicated.

## 4. Grounding corrections

Updated system prompt version:

`evidence-grounded-rag:1.3.0`

The prompt now requires:

- no ordinary movement event to be described as detected speeding;
- POSSIBLE_SPEEDING to be an Analyzer-derived classification;
- positive claims to cite a compatible POSSIBLE_SPEEDING document;
- no independent comparison of unrelated movement maxima and limits;
- missing evidence not to be described as compliance or full-dataset absence.

The answer path now rejects positive speeding claims whose citations contain
only ordinary movement or unrelated document types. This deterministic check
is a guard, not proof of real-model factual correctness.

## 5. Retrieval findings

Advanced mode now recognizes Russian phrases for exceeding speed, including
“чаще превысил” and “превышение скорости”, and infers
`POSSIBLE_SPEEDING`. Advanced structured questions skip vector search and
enumerate the complete published corpus.

Default Semantic mode remains unchanged in its fundamental behavior. It can
still retrieve movement documents for a broad natural-language speed question.
This session does not hardcode the owner’s question or names.

## 6. Structured possible-speeding aggregation

For possible-speeding Advanced questions, the answer path:

- enumerates complete matching corpus documents;
- counts distinct source event IDs, source interval IDs, or document IDs;
- does not count movement chunks or hierarchy summaries;
- includes explicitly selected drivers with zero events;
- reports tied counts;
- never converts raw event count into per-hour/per-kilometer frequency;
- labels all inference as possible, not legal violation.

## 7. Slow answer timing

Baseline saved execution for:

`Кто из водителей чаще превышал скорость?`

| Metric | Baseline |
|---|---|
| Top-K | 30 |
| Embedding request | 819.106 ms |
| Vector search | 51.584 ms |
| Retrieved documents | 30 |
| Context documents | 15 |
| Context evidence tokens | 9183 |
| Provider-reported input tokens | 12510 |
| Provider-reported output tokens | 183 |
| Answer timer | 17846.934 ms |

Baseline `answer_total` measured answer preparation plus retrieval/generation
and was not a provider-only timer. It did not include the later
answer-history persistence stage in the existing implementation.

Detailed timers now distinguish:

- request validation;
- dataset/index resolution;
- query preparation;
- query embedding provider request;
- vector search;
- retrieval HTTP requests;
- document loading;
- context construction;
- local token counting;
- LLM provider request;
- response parsing/validation;
- freshness revalidation;
- answer-history persistence;
- total backend execution.

## 8. Context composition

Baseline context:

- included evidence documents: 15;
- returned retrieval documents: 30;
- context token count: 9183;
- context budget: 12000;
- provider input tokens: 12510;

The code separately serializes system prompt, question, evidence and metadata.
No confirmed duplicate evidence document was found in the supplied D1–D7
citation set. The 15 selected documents remain the only D-cited evidence,
although response diagnostics retain retrieved-document summaries separately.

The context builder now reports:

- system prompt token count;
- question token count;
- evidence-document token count;
- serialized context token count;
- citation/metadata overhead;
- local-token counting time;
- duplicated document ID count.

No essential evidence was truncated or removed for performance reasons.

## 9. Before/after live measurements

Owner-performed live measurements remain required.

| Metric | Baseline | After live acceptance |
|---|---:|---:|
| Embedding ms | 819.106 | |
| Vector search ms | 51.584 | |
| LLM provider ms | 17846.934 answer timer, external not isolated | |
| Provider input tokens | 12510 | |
| Provider output tokens | 183 | |
| Context documents | 15 | |
| Context tokens | 9183 | |
| Answer total backend ms | 17846.934 baseline | |

No latency improvement is claimed until repeated measurements are performed.

## 10. Changed files

- `components/rag/app/context.py`
- `components/rag/app/answer.py`
- `components/rag/retrieval/query_understanding.py`
- `components/rag/retrieval/service.py`
- `components/rag/app/templates/assistant.html`
- `components/rag/tests/test_answer.py`
- `components/rag/tests/test_retrieval.py`
- `docs/semantic-retrieval.md`

## 11. Automated tests

Complete RAG suite:

- 99 passed;
- 1 warning;
- no failures.

Focused result:

- 46 Answer/Retrieval tests passed.

Tests cover movement-only incorrect claims, valid possible-speeding support,
zero-event drivers, tie counts, advanced filter inference, context accounting,
timing fields and citation integrity.

Mocked tests do not prove real LLM factual accuracy.

## 12. Docker and preservation

Rebuilt only RAG.

RAG image:
`sha256:e9d5660816aeb2069c9f9194b30f8d7c8ecbd4d62babb19f579fc6fe57d6210e`

All six `rag-track-rag` services are healthy.

Preserved:

- 1404-document corpus;
- published index;
- all 11 saved answer-history entries;
- datasets and named volumes;
- embedding cache.

No OpenAI request was made. No corpus, index or answer history was deleted.

## 13. Manual acceptance

Owner should repeat without changing the corpus/index:

1. `Опиши случаи возможного превышения скорости.`
2. `Кто из водителей чаще превышал скорость?`

Expected deterministic behavior:

- no speeding event is inferred from ordinary movement alone;
- no numeric maximum and road limit is paired unless supported by compatible
  Analyzer possible-speeding evidence;
- final_demo Advanced comparison reports zero possible-speeding events where
  complete evidence is empty;
- the UI exposes separate timing stages and context token composition.

Owner performs visual/accessibility acceptance manually.

## 14. Remaining limitations

- real-model accuracy is not proven by unit tests;
- no live paid answer/embedding request was repeated;
- no new latency improvement is claimed;
- no recall/precision/answer-accuracy benchmark was run;
- default Semantic retrieval may still rank movement documents for broad speed
  questions;
- the missing corpus event count cannot be converted into a speed-compliance
  conclusion.
