# Session 07.3 — сводный итоговый отчёт приёмки

## Резюме и границы доказательств

Реализован работающий RAG answer path: exact retrieval из выбранного
опубликованного корпуса, ограниченный контекст, OpenAI generation с
request-local цитатами, отдельная ветка ограниченных структурированных
подсчётов/расчётов и сохранение истории. Поздняя корректировка группировки
по водителю и типу документа устранила конкретный пробел: первый live-ответ
про движение и остановки содержал только движение, после исправления
контекст включил оба запрошенных типа.

Этот отчёт сводит исходные результаты Session 07.3 и позднюю targeted
проверку. Новые OpenAI-запросы в рамках подготовки отчёта **не выполнялись**.
Обычная answer generation и query embedding в live acceptance были вызваны
по два раза за Session 07.3; retries не зарегистрированы. Никаких утверждений
о Recall@K, Precision@K, MRR, общей точности или faithfulness не делается.

Статусы матрицы означают:

- **IMPLEMENTED** — поведение реализовано в пределах явно указанного
  ограниченного scope.
- **PARTIALLY_IMPLEMENTED** — имеется часть поведения или ограниченная
  версия, но требование не покрыто полностью.
- **NOT_IMPLEMENTED** — реализации не найдено.

## 1. Матрица требований и реализации

| Требование | Статус | Реализация и граница |
|---|---|---|
| `LLMProvider` abstraction | IMPLEMENTED | Structural `Protocol` в [provider.py](../../components/rag/llm/provider.py); результат и типизированная ошибка в [models.py](../../components/rag/llm/models.py). Реально поставлен только OpenAI-адаптер, иных backend’ов нет. |
| OpenAI LLM integration | IMPLEMENTED | [OpenAILLMProvider](../../components/rag/llm/openai_provider.py): Chat Completions, JSON mode, usage/model/request IDs, safe error mapping, bounded retries. Живой `gpt-4o-mini` вызван в двух answer acceptance запросах. |
| Capability-aware model discovery | PARTIALLY_IMPLEMENTED | Реестр моделей и capability tags в [configuration.py](../../components/rag/llm/configuration.py), inventory adapter и GET `/api/v1/llm/models` в [main.py](../../components/rag/app/main.py). Реестр — конфигурационная декларация; live discovery сверяет provider inventory, но не доказывает runtime capability. Сам discovery endpoint в acceptance не вызывался. |
| Explicit LLM selection | PARTIALLY_IMPLEMENTED | Серверная конфигурация выбирает `OPENAI_LLM_MODEL`, а allowlist отклоняет неизвестную модель. У answer API и страницы Assistant нет per-request/model selector; клиент не может выбрать модель. |
| Generation configuration | IMPLEMENTED | [LLMConfiguration](../../components/rag/llm/configuration.py): provider/model, max output tokens, temperature, timeout, retry bounds; настройки сервера через [config.py](../../components/rag/config.py) и Compose. Запрос не может передать собственный endpoint или ключ. |
| Evidence routing | PARTIALLY_IMPLEMENTED | [answer_query](../../components/rag/app/answer.py) маршрутизирует `STRUCTURED_AGGREGATION` к Analyzer-backed calculation, empty eligible set — к `NO_EVIDENCE`, прочие запросы — к LLM. `EXHAUSTIVE_EVIDENCE` маркируется как неполный Top-K, но не переключает semantic search на полную выдачу. |
| Structured Evidence Service | PARTIALLY_IMPLEMENTED | Нет самостоятельного `StructuredEvidenceService`/отдельного service module. Ограниченная логика находится в `_answer_aggregation`, `_aggregate_events`, `_aggregate_corpus_documents` в [answer.py](../../components/rag/app/answer.py), транспорт и полная пагинация — в [AnalyzerClient](../../components/rag/app/clients.py). |
| Deterministic event counts | PARTIALLY_IMPLEMENTED | Подсчитываются опубликованные Analyzer event rows типов `MOVEMENT`, `STOP`, `OBSERVATION_GAP`, `GPS_OUTLIER`; для зарегистрированных enriched document types отдельно считается число опубликованных документов. Это число обнаруженных/сохранённых Analyzer записей, не ground-truth и не число всех событий реального мира. Подтверждено unit-тестами с fixture, не live числовой сверкой. |
| Observed movement distance | PARTIALLY_IMPLEMENTED | Для целых movement events суммируется Analyzer `distance_meters`; отсутствующее/невалидное значение даёт `INSUFFICIENT_EVIDENCE`. Это оценка GPS displacement Analyzer, не фактический пробег по дорогам. Проверено unit-тестом на фиктивных данных; live calculation не выполнялся. |
| Observed stop duration | NOT_IMPLEMENTED | Запрос duration проходит только для `MOVEMENT_SEGMENT`. Для `STOP_EVENT` расчёт длительности отклоняется. Наблюдаемые stop documents можно семантически процитировать, но точной структурированной суммы stop duration нет. |
| Partial-period semantics | PARTIALLY_IMPLEMENTED | Event count использует интервальное пересечение; duration движения суммирует пересечение каждого события с выбранным периодом; distance отклоняется, если событие выходит за границу периода, вместо пропорционального распределения. Эти поведения покрыты тестами. Enriched document count post-filter имеет граничное условие `ended_at < start` в `_filter_document_rows`; ровно заканчивающийся на `start` документ локальный фильтр сам по себе не исключит. Точный half-open контракт для этой ветки не подтверждён и требует исправления/проверки до использования как точного подсчёта по времени. |
| Multi-driver qualitative comparison | PARTIALLY_IMPLEMENTED | Driver resolver допускает несколько driver IDs для сравнения; answer retrieval получает кандидатов по driver groups, контекст round-robin балансирует по driver/type. Генерация может описательно сопоставить включённые свидетельства, но полнота каждого водителя не гарантируется. |
| Multi-driver quantitative comparison | NOT_IMPLEMENTED | Structured calculations при нескольких driver IDs отправляют Analyzer запрос без единственного `driver_id` и возвращают один общий aggregate. Нет разбиения чисел/сумм по каждому водителю и детерминированной сравнительной таблицы. |
| Exhaustive evidence handling | PARTIALLY_IMPLEMENTED | Intent `EXHAUSTIVE_EVIDENCE`, `complete_answer_guaranteed=false`, Top-K limitation и `top_k` максимум 100 явно сигнализируют неполноту. Полного перечисления semantic evidence через answer retrieval нет. Полное перечисление доступно только отдельным ограниченным структурированным путём ниже. |
| Context Builder | IMPLEMENTED | [build_evidence_context](../../components/rag/app/context.py): разрешённые поля, обрезка текста, citation IDs, сортировка round-robin по driver/type. |
| Context token budgeting | IMPLEMENTED | Локальный tokenizer из tiktoken, context budget до 12 000 evidence tokens, максимум 40 документов и 3 000 символов content на документ; тест проверяет, что заданный budget не превышен. |
| Evidence deduplication | NOT_IMPLEMENTED | Явного дедупликатора документов/events по IDs или checksum в Context Builder и structured aggregation нет. Уникальность обычных semantic rows обеспечивается таблицей/запросом; source event IDs для enriched-document citation сводятся к set, но это не дедуплицирует сами строки или агрегаты. |
| Group-aware evidence coverage | IMPLEMENTED | Последний fix: [search_exact_cosine_by_group](../../components/rag/vector_store/repository.py) ограничивает кандидатов до 3 на driver/type group; [search_retrieval](../../components/rag/retrieval/service.py) round-robin ограничивает объединение исходным `top_k`; Context Builder вычисляет отсутствующие requested drivers/types, прокидывает coverage в prompt и понижает confidence до LOW при пропуске. Live-ответ подтвердил 3 movement + 3 stop. |
| Versioned system prompts | IMPLEMENTED | `SYSTEM_PROMPT_VERSION = evidence-grounded-rag:1.0.0` и русский policy prompt находятся в [context.py](../../components/rag/app/context.py); версия включена в ответ diagnostics. |
| Citation mapping and validation | IMPLEMENTED | Evidence получают `D1…`; generated JSON валидируется `GeneratedAnswer`, неизвестные citation IDs отклоняются, ответные citations строятся только из request-local map в [answer.py](../../components/rag/app/answer.py). Unit-тест проверяет отказ на неизвестную ссылку; live citations соответствуют реально включённым документам. |
| Prompt-injection protection | PARTIALLY_IMPLEMENTED | Система явно считает документный текст недоверенным, запрещает следовать инструкциям и не предоставляет tools/SQL execution. Это defense-in-depth prompt policy, а не гарантия против prompt injection; отдельной live adversarial-оценки нет. |
| Insufficient-evidence handling | IMPLEMENTED | Пустая выборка возвращает `NO_EVIDENCE` без generation; неподдерживаемые/неполные структурированные расчёты возвращают `INSUFFICIENT_EVIDENCE`; отсутствие контекста в пределах token budget выдаёт ошибку до вызова LLM. |
| Clarification outcomes | PARTIALLY_IMPLEMENTED | Resolver помечает неоднозначное/неизвестное имя, API прекращает поиск с `CLARIFICATION_REQUIRED`; unit-тест подтверждает отсутствие provider и candidate-count вызовов. Это не интерактивный диалог: пользователь должен уточнить имя или передать driver ID и повторить запрос. |
| Provider failure handling | IMPLEMENTED | OpenAI ошибки credential/permission/model/quota/rate-limit/timeout/network/provider маппятся в безопасные коды; retry только transient и ограничен. Есть unit-тесты bounded retry и unsupported model. |
| Freshness validation after generation | IMPLEMENTED | После структурированного расчёта или LLM generation `answer_query` повторно проверяет test revision, corpus и index через retrieval freshness path; при изменении возвращает `SOURCE_CHANGED_DURING_ANSWER`. Source inspected и unit tests для соседней retrieval freshness логики; гонка изменения во время live generation не моделировалась. |
| Persistent answer history | IMPLEMENTED | Core-owned `rag_answer_history`, UUID и JSONB payload, лимит 100/test, least-privilege grants; `history.py` и GET/POST answer routes в [main.py](../../components/rag/app/main.py). Live list/detail API подтвердили сохранённый ответ. |
| Answer Inspection UI | PARTIALLY_IMPLEMENTED | Server-rendered `/assistant` и POST `/ui/answers` показывают выбор корпуса/index, фильтры, ответ, citations, limitations и diagnostics; шаблон [assistant.html](../../components/rag/app/templates/assistant.html). GET UI route проверен HTTP 200 и содержит выбранный test/history. POST UI, визуальная и accessibility приёмка не выполнялись; LLM dropdown отсутствует. |

## 2. Структурированные расчёты: фактический scope

### Источники и смысл полноты

Event-based расчёты читают полные страницы опубликованных Analyzer run events
через `GET /api/v1/tests/{test_id}/analysis-runs/{run_id}/events`. Клиент
перебирает страницы по 100 строк, валидирует `total/page_size` и прекращает
обработку с `STRUCTURED_EVIDENCE_LIMIT_EXCEEDED` при более чем 5 000 строках.
Enriched document counts используют
`GET /api/v1/tests/{test_id}/corpora/{corpus_id}/documents`, также с полной
пагинацией и пределом 10 000 документов. Неполный ответ Analyzer отклоняется,
а не считается успешным полным ответом.

`complete_source_enumerated=true` означает перечисление соответствующего
опубликованного Analyzer API набора в установленных лимитах. Это не
гарантирует полноту относительно реальной поездки, Ground Truth, потерь GPS
или алгоритмически не обнаруженных событий. Счётчик event API считает
записи-результаты Analyzer, а `POSSIBLE_SPEEDING`/`CITY_*` считает
опубликованные документы соответствующего типа. Эти значения не являются
числом подтверждённых реальных нарушений/посещений.

Клиент не реализует отдельную дедупликацию event rows по `event_id` перед
подсчётом/суммированием. Корректность предполагает, что Analyzer API
возвращает каждую опубликованную запись ровно один раз в пагинации; этот
инвариант не проверялся отдельным live-тестом пагинации. Для
`source_event_ids` в enriched-document citation одинаковые ID сводятся к
set, однако само число считается по строкам документов.

### Поддерживаемые операции

| Операция | Реальный результат | Ограничения |
|---|---|---|
| Count detected events | Count записей Analyzer типов `MOVEMENT`, `STOP`, `OBSERVATION_GAP`, `GPS_OUTLIER`; при явном типе — соответствующий поднабор. | Полный опубликованный API result до 5 000 строк; это не world/ground-truth event count. Без типа считает доступные event types, а не произвольные semantic document types. |
| Count enriched documents | Count опубликованных документов `POSSIBLE_SPEEDING`, `CITY_VISIT`, `CITY_PROXIMITY` одного типа. | До 10 000 строк; count документов, не обязательно уникальных underlying events. Multi-type запрос отклоняется. |
| Sum movement distance | Сумма `distance_meters` для целиком попавших в период `MOVEMENT` событий. | Только тип `MOVEMENT_SEGMENT`; пропорционального деления нет; null/invalid distance и частичное событие ведут к insufficient evidence. Метрика Analyzer — GPS-derived, не road mileage. |
| Sum movement duration | Сумма интервалов движения, обрезанных по запрошенному диапазону. | Только `MOVEMENT_SEGMENT`; суммируются event durations, поэтому параллельное движение разных водителей может дать сумму больше календарного elapsed time. |
| Sum stop duration | Не поддерживается. | `STOP_EVENT` duration отклоняется как несовместимый тип; stop duration нельзя считать по данному structured branch. |
| Per-driver count/distance/duration comparison | Не поддерживается как сравнительная операция. | Для нескольких водителей получается общий aggregate, без breakdown по UUID/имени. |

### Интервалы, provenance и исторические source IDs

Event filtering использует пересечение интервалов с выбранным временем:
пустые/невалидные или timezone-naive timestamps отбрасываются; моментные
записи фильтруются как точки; для непустых интервалов соблюдаются границы
пересечения. Duration считается по clipped overlap. Distance требует, чтобы
каждый учтённый event целиком находился внутри диапазона; частичный интервал
не распределяется пропорционально, расчёт прекращается.

`source_interval_ids` не используются Structured Evidence path. В
исторических semantic documents эти массивы могут быть пустыми; для новых
документов миграция 005 может их заполнять. Отсутствие interval IDs не
приводит к восстановлению/переизданию корпусов и не мешает event counts или
movement calculations, если Analyzer event API выдаёт нужные event rows и
timestamps. Но оно означает, что этот path не доказывает соответствие
semantic document конкретным исходным GPS intervals. Enriched-document count
опирается на опубликованные document rows и их временные поля, не на
`source_interval_ids`.

Обнаруженное ограничение: `_filter_document_rows` отклоняет строку при
`ended_at < start`, а не `ended_at <= start`. Поэтому локальная post-filter
сама по себе оставит документ, заканчивающийся ровно на exclusive start
границе. Предшествующий Analyzer API filter может сузить результат, но точная
half-open граница этой document-count ветки не подтверждена. До исправления
или отдельного доказательства API semantics такие граничные document counts
нельзя считать принятыми как точные.

## 3. Сводная live acceptance

Оба запроса использовали существующий `DEMO_Mixed`, revision 1:

- Test: `3844e05d-79bd-4a8e-bacc-797fbf48af15`.
- Corpus: `dd997187-6f76-58dc-ab46-d361b2570da1`.
- READY index: `9c334820-4953-5bbb-86c1-db729d7b6ad2`,
  `text-embedding-3-small`, 1536 dimensions.
- Driver: DR-001, Анастасия Захаров,
  `82de2e77-9587-50c1-aab5-53030dc17f9f`.
- Effective document types: `MOVEMENT_SEGMENT`, `STOP_EVENT`; без date и
  evidence-quality ограничений.

### Первый live-ответ — обнаруженное ограничение

**Вопрос:** «Опишите события движения и остановки водителя Анастасии
Захаровой.»

Resolver выбрал DR-001 и оба типа документов; eligible set — 95 документов;
answer context содержал 6 результатов, и все шесть были movement. Модель
описала поездки, не предоставив stop evidence, несмотря на вопрос про
остановки. Цитаты были request-local, но покрытие запроса оказалось
недостаточным. Это наблюдение привело к group-aware correction; этот
результат не считается успешным подтверждением полного ответа.

- Model: `gpt-4o-mini` / `gpt-4o-mini-2024-07-18`.
- Query embedding: 1 request, 0 retries, 32 tokens; около 1,82 s.
- PostgreSQL search: около 40 ms; retrieval total около 7,66 s.
- Generation: 1 request, 0 retries, 1 949 input / 277 output tokens,
  около 6,33 s; answer pipeline около 21,70 s.
- Сохранённое краткое содержание результата: поездки были описаны, остановки
  пропущены; ответ имел citations на включённые movement documents и
  limitation про неполноту Top-K.

### Исправленный live-ответ — группировка по типам

**Вопрос:** «Опишите события движения и остановки водителя Анастасии
Захаровой.»

Resolver: `RESOLVED` как DR-001 методом
`exact_or_russian_inflected_name`; filters — driver UUID и оба типа.
Eligible 95, returned 6 при `top_k=10`; SQL window ranking ограничил каждый
тип тремя документами, затем answer retrieval объединил их. Все шесть
результатов относятся к DR-001, ровно три — `MOVEMENT_SEGMENT`, три —
`STOP_EVENT`; контекст сообщает нулевые missing requested drivers/types.

Фактический ответ перечислил 3 поездки и 3 GPS-остановки с цитатами D1–D6,
включая: движение 36,1 км/32 минуты 8 января; остановки 44 минуты 5 января
(04:53–05:37 и 10:22–11:06 UTC), остановку 44 минуты 6 января
(09:59–10:43 UTC), движения 41,4 км/37 минут 9 января и 45,5 км/32 минуты
12 января. Сохранены оговорки, что остановка не доказывает отдых, дистанция
геодезическая, Top-K не гарантирует полноту.

| Citation | Тип | Document ID | Cosine distance | Similarity |
|---|---|---|---:|---:|
| D1 | `MOVEMENT_SEGMENT` | `14baa524-68cb-5d2f-8129-ef2ffd291197` | 0,444090 | 0,555910 |
| D2 | `STOP_EVENT` | `aad497d2-9fe1-5018-98b6-bbb51e16bb78` | 0,448127 | 0,551873 |
| D3 | `MOVEMENT_SEGMENT` | `3e05613f-c493-55fe-8d73-e91d17dc0b98` | 0,444223 | 0,555777 |
| D4 | `STOP_EVENT` | `2fad4fc3-455b-5d4a-ab08-045466400cf8` | 0,448500 | 0,551500 |
| D5 | `MOVEMENT_SEGMENT` | `988d0568-ff14-567e-9502-b03f6830bff3` | 0,444482 | 0,555518 |
| D6 | `STOP_EVENT` | `297a6960-424b-53b4-9ecb-909a50341f32` | 0,448720 | 0,551280 |

Числа в ответе взяты из процитированных retrieved documents. Независимая
сверка этих значений с перечисленными Analyzer events в live acceptance не
проводилась; поэтому это не независимая проверка numerical answer accuracy.

- Model: `gpt-4o-mini` / `gpt-4o-mini-2024-07-18`.
- Query embedding: 1 request, 0 retries, 32 provider-reported tokens,
  1 497,168 ms.
- PostgreSQL/pgvector search: 16,570 ms; retrieval total: 11 416,969 ms.
- Generation: 1 request, 0 retries, 2 031 input / 308 output tokens,
  4 988,200 ms; answer pipeline: 22 566,862 ms.
- Answer history ID: `2a2d4d7d-5995-48db-a66e-5337904d860c`; запись
  проверена через GET списка и GET конкретного ответа.

### Сценарии, для которых в этой сессии нет live-доказательств

- Живой точный count движения/остановок, stop duration, distance aggregate и
  сравнительная таблица по нескольким водителям не выполнялись.
- Не запускался отдельный live-запрос с `EXHAUSTIVE_EVIDENCE`, ambiguous
  driver clarification, no-match, explicit evidence-quality filter или
  provider-failure response в Session 07.3. Предыдущая Session 07.2 содержит
  собственные retrieval сценарии, но они не являются ответной/LLM-проверкой
  Session 07.3.
- Provider model discovery endpoint не вызывался в рамках acceptance.
- Дополнительные live-вопросы потребуют отдельного одобрения и бюджета;
  в рамках этого отчёта они не запрашивались.

## 4. Автоматизированная проверка и отдельные evidence classes

### Результаты тестов Session 07.3

| Набор | Существующий зафиксированный результат | Статус / замечание |
|---|---:|---|
| RAG | Финальный полный suite после correction: **54 passed**. В focused answer+retrieval subset — 34 passed; это subset того же validation, не прибавляется повторно к suite total. | Пройдено; одно предупреждение зависимости Starlette/AnyIO. Ранее до correction было 51 passed, это исторический результат, не отдельное дополнительное покрытие в итоговом total. |
| Core | **12 passed, 8 skipped**. | Зафиксированный результат основной Core suite; все 8 skips остаются skips. |
| Analyzer | **61 passed**. | Зафиксированный результат Session 07.3. |
| Generator | **52 passed, 7 deselected**. | Live routing integration не запускался; deselected не считаются passed или skipped. |
| Core isolated PostgreSQL integration | Не запускались в Session 07.3. | Безопасный отдельный `TEST_DATABASE_URL`/DB не был настроен; destructive tests к demonstration DB не направлялись. |

RAG answer tests покрывают JSON-mode adapter, retry/unsupported-model
behaviour, token budget, групповой coverage, half-open event filter и
duration clipping, fixture-based movement sum, отказ на частичном distance
event, schema validation/citations, short-circuit пустой выборки и history
mocking. В тестовой фикстуре проверяется сумма 1 500 m; в тесте ответа с
mocked Analyzer проверяется 1,25 km по подставленному event. Это ожидаемые
значения тестовых данных, не независимо измеренные значения демонстрационного
набора и не live Analyzer verification.

В прежнем отчёте Session 07.2 документированы отдельные retrieval suite
результаты и isolated PostgreSQL/pgvector checks; они сохранены в
[session-07.2.md](./session-07.2.md) и здесь не включены повторно в totals
Session 07.3. Там же зафиксированы unrelated Core UI pagination test
failures конкретной отдельной прогона 07.2; они не принадлежат результату
Core 12/8 этой сессии.

### PostgreSQL/pgvector

- **Live-verified:** новая group-ranking SQL (`ROW_NUMBER() PARTITION BY
  document_type`) выполнилась на PostgreSQL/pgvector в существующей
  опубликованной DEMO_Mixed схеме; exact cosine результаты содержали три
  документа каждого типа и соблюдали driver/type constraints.
- **Ранее проверено в Session 07.2 на изолированной временной PostgreSQL
  базе:** exact cosine order, deterministic UUID tie ordering, metadata
  filters before Top-K, interval overlap, empty candidate set и test-schema
  isolation — PASS согласно отдельному отчёту.
- **Unit-only/source-inspected:** structured calculation logic, pagination
  client guards, partial-period distance rejection и stale/index validation.
- **Не выполнено:** destructive integration test именно Structured Evidence
  Service на isolated DB; live check конкурирующего изменения source во время
  LLM generation.

### HTTP/UI

- **Live HTTP:** answer POST и история GET list/detail проверены на RAG API;
  исправленный ответ присутствовал в истории.
- **Live HTTP:** `GET /assistant?test_id=…` вернул `200 text/html`, 13 157
  bytes; HTML содержит заголовок помощника, выбор опубликованного корпуса,
  раздел недавней истории и проверенный answer ID.
- **Не проверено:** UI form POST `/ui/answers`, визуальная корректность,
  keyboard/accessibility, screen-reader поведение. Браузер и screenshots
  запрещёнными способами не использовались.

### Безопасность и владение данными

- RAG использует опубликованные Analyzer APIs и разрешённые embedding/index/
  answer-history таблицы; Core создаёт answer-history table и grants
  `SELECT, INSERT, DELETE` для роли RAG, retention ограничен 100 записей на
  test schema. Ответ не даёт RAG права на Core jobs/locks.
- Предшествующая проверка migration 006 зафиксировала её применение к 45
  test schemas и отсутствие у RAG `SELECT` на `ground_truth_events`.
  Содержимое Ground Truth не читалось; текущая live acceptance обращалась к
  опубликованному corpus, а не к Ground Truth.
- Prompt запрещает выполнение инструкций из документов; приложение не
  передаёт модели tools и не исполняет сгенерированный SQL.
- Отдельная adversarial prompt-injection кампания не проводилась; prompt
  instruction нельзя считать доказанной защитой от всех атак.

## 5. Provider usage и бюджет

Никаких provider requests при подготовке этого отчёта не сделано. Все
зафиксированные Session 07.3 live answer calls приведены ниже:

| Live acceptance | Embedding calls/retries/tokens | LLM calls/retries/model | LLM input/output tokens |
|---|---|---|---:|
| Первый, неполное покрытие | 1 / 0 / 32 | 1 / 0; `gpt-4o-mini-2024-07-18` | 1 949 / 277 |
| После group-aware correction | 1 / 0 / 32 | 1 / 0; `gpt-4o-mini-2024-07-18` | 2 031 / 308 |
| **Известный итог Session 07.3** | **2 calls, 0 retries, 64 reported tokens** | **2 calls, 0 retries** | **3 980 / 585** |

Latency первого вызова в доступной acceptance заметке округлена: embedding
около 1,82 s, search около 40 ms, retrieval около 7,66 s, generation около
6,33 s, pipeline около 21,70 s. Во втором вызове точные latency сохранены в
разделе live evidence выше. Неизвестные стоимости денег из token usage не
вычислялись; другие Session 07.2 embedding calls в таблицу Session 07.3 не
включены.

## 6. Baseline и Compose

В последней read-only API проверке после исправления:

| Корпус | Документы / vectors | Corpus checksum | READY index | Embedding runs |
|---|---:|---|---|---:|
| DEMO_Mixed | 491 / 491 | `cd906d4af247a247df6aaddb5031b87affaaebdb73ac94846a0e361120763cf9` | `9c334820-4953-5bbb-86c1-db729d7b6ad2` | 2 |
| DEMO_Speeding | 95 / 95 | `38dca7bb65bae6f2ad6e45740ac737f5ab42e8f78d95e800a54ae13f64deccb2` | `a0d69bbe-3eec-5d30-8d6c-85abadf78a27` | 1 |
| DEMO_GPS_Failures | 184 / 184 | `5205fe82499948869f080afdd22c75c7a4688bcee87c657cc04ff95af12d3b16` | `ec8a8d3d-82a3-59d0-b4b7-a4fc200bc68f` | 1 |
| DEMO_Baseline | 6 / 6 | `abd75c541c366eab44803ac9143aa18825b067ba74bd03da801a21da9c275571` | `9b24d686-dee0-5fed-a1dd-1d19221772c1` | 3 |
| **Итого** | **776 / 776** | Четыре checksum совпадают с baseline Session 07.2 | Прежние 4 IDs | **7** |

Не выполнялись corpus republish, ingestion или re-embedding. Прежние corpus
checksums, index IDs/status и embedding run counts сохранены. Строгое
побайтовое равенство vector hashes для всех корпусов не заявляется:
ограничение исходного GPS_Failures snapshot описано в
[session-07.2.md](./session-07.2.md).

Перед targeted пересозданием RAG были проверены ownership/Compose labels,
порты и отсутствие jobs в `PENDING`, `RUNNING`, `CANCELLING`. Пересобран и
пересоздан только сервис `rag` проекта `rag-track-rag`; named volumes не
удалялись, остальные контейнеры не пересоздавались. После этого все шесть
Compose-сервисов были `healthy`, Core и RAG readiness отвечали HTTP 200.
Порт RAG 18083 сохранился. Ground Truth не читался.

## 7. Фактические блокеры, ограничения и готовность к Session 08

### Блокеры полного принятия требований Session 07.3

1. Нет Structured Evidence Service как изолированного и протестированного
   компонента; текущая limited implementation встроена в answer orchestrator.
2. Не реализованы structured stop duration и per-driver quantitative
   comparison; exhaustive semantic retrieval не перечисляет весь корпус.
3. Нет явной UI/per-request настройки LLM model; selection выполняется только
   серверной конфигурацией.
4. Не выполнена явная evidence deduplication перед агрегированием.
5. Граница времени в enriched-document count path требует уточнения/
   исправления для half-open интервала.
6. Нет live проверки структурированных чисел против полного Analyzer API;
   нет независимой numerical verification по процитированным событиям.
7. Отдельные Core PostgreSQL integration tests в Session 07.3 пропущены из-за
   отсутствия безопасной изолированной DB; UI POST и ручная accessibility
   проверка не выполнены.

### Решение по готовности

У answer path есть работающий и live-проверенный базовый сценарий, а
коррекция coverage и persistent history подтверждены. Однако перечисленные
функциональные и validation gaps означают, что **Session 07.3 не следует
объявлять полностью принятой по всему списку требований**, и данный отчёт
сам по себе не является разрешением начинать Session 08. Нужна отдельная
приёмка/приоритизация оставшихся требований и одобрение дополнительного
live-провайдера бюджета там, где live evidence необходим.

В рамках текущей задачи никаких изменений функциональности, tuning,
оптимизации или работ Session 08 не выполнялось.
