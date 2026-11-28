# Session 07.2 — финальная приёмка semantic retrieval

## Результат

Приёмка завершена в границах Session 07.2. Новая функциональность, агрегация,
LLM generation, настройка качества/скорости и Session 07.3 не начинались.
Использовались только существующие опубликованные DEMO-корпуса и READY-индексы.
Корпуса не перепубликовывались; ingestion и re-embedding не запускались.

Реализация соответствует границам [архитектуры](../architecture.md),
[компонентов](../component-boundaries.md), [контракту RAG](../../contracts/api/rag.openapi.yaml)
и [контракту тестовой БД](../../contracts/database/test-schema.md).
Сохраняются исходный контракт `location_history`, изоляция Analyzer/RAG от
Ground Truth и ограничение Top-K: выдача является набором свидетельств, а не
гарантированно полным ответом.

## Live-проверки retrieval

Все времена — фактически возвращённые API значения в миллисекундах:
embedding / поиск в PostgreSQL / весь запрос. Расстояние — cosine distance;
similarity — `1 - distance`. Для пустых результатов эти метрики неприменимы.

### Идентификаторы использованных данных

| Тест | Test ID | Corpus ID | Embedding index ID |
|---|---|---|---|
| DEMO_Mixed | `3844e05d-79bd-4a8e-bacc-797fbf48af15` | `dd997187-6f76-58dc-ab46-d361b2570da1` | `9c334820-4953-5bbb-86c1-db729d7b6ad2` |
| DEMO_GPS_Failures | `13b04aa9-3c9f-4310-b6c2-5f8e94bbee5a` | `326c75e7-5b8a-5f91-979b-e1bee72ae5a8` | `ec8a8d3d-82a3-59d0-b4b7-a4fc200bc68f` |
| DEMO_Speeding | `cdca4cb8-0dbe-4ce5-888b-a2c4ba4635d6` | `f976eb69-3d0b-5ecb-b4f4-e31cf35e9428` | `a0d69bbe-3eec-5d30-8d6c-85abadf78a27` |

### 1. Движение, склонённое имя и совместные фильтры

- **Запрос:** «Найди перемещения Анастасии Захаровой за 5 января 2026 года».
- **Окружение:** DEMO_Mixed; IDs приведены выше.
- **Водитель:** успешно разрешён как DR-001, Анастасия Захаров,
  `82de2e77-9587-50c1-aab5-53030dc17f9f`. Форма «Захаровой» разрешилась
  детерминированным русским resolver.
- **Фильтры:** этот driver UUID; UTC полуоткрытый интервал
  `[2026-01-04T19:00:00Z, 2026-01-05T19:00:00Z)` (локальный день
  Asia/Almaty); `MOVEMENT_SEGMENT`; качество не ограничено.
- **Intent и количество:** `SEMANTIC_EVIDENCE_LOOKUP`; eligible 11, returned 5.
- **Результаты:** `858e3540-5cd3-5345-8bd9-28352331081d` —
  движение на 75,0 км за 57 минут; distance `0.487545`, similarity `0.512455`.
  Второй документ: `3997d003-d43c-58f2-a065-0bed6599640a`. Выдача содержала
  только DR-001 и `MOVEMENT_SEGMENT`; нарушения date/type/driver фильтров не
  обнаружены.
- **Provider и время:** 1 запрос, 0 retries, 30 provider tokens;
  `2283.570 / 11.643 / 3139.438`.

Этот один live-запрос одновременно подтверждает driver-specific movement,
обработку склонённого имени и комбинирование driver/date/document-type
фильтров.

### 2. GPS observation gaps

- **Запрос:** «Найди пропуски GPS у водителя DR-001».
- **Окружение:** DEMO_GPS_Failures; IDs приведены выше.
- **Водитель:** DR-001, Алия Захаров,
  `413ca305-57e9-5c81-8475-023a5821d388`, разрешён.
- **Фильтры:** driver UUID; `OBSERVATION_GAP`; без временного и quality
  ограничения.
- **Intent и количество:** `SEMANTIC_EVIDENCE_LOOKUP`; eligible 26, returned 5.
- **Результаты:** `6d71f58e-7595-5416-adc3-23fb84d5f9c2` — разрыв 136 минут,
  distance `0.453791`, similarity `0.546209`; также
  `eae289f9-9486-56df-9d44-0844cda7cb3c` — разрыв 18 минут. Все проверенные
  результаты относятся к DR-001 и `OBSERVATION_GAP`.
- **Provider и время:** 1 запрос, 0 retries, 16 tokens;
  `756.024 / 9.055 / 1295.471`.

### 3. Возможное превышение скорости

- **Запрос:** «Найди возможные превышения скорости».
- **Окружение:** DEMO_Speeding; IDs приведены выше.
- **Водитель:** не указан; driver filter отсутствует.
- **Фильтры:** inferred `POSSIBLE_SPEEDING`; остальные не заданы.
- **Intent и количество:** `SEMANTIC_EVIDENCE_LOOKUP`; eligible 0, returned 0.
  Проверка опубликованных документов подтвердила, что в этом корпусе нет
  документов типа `POSSIBLE_SPEEDING` (95 документов корпуса относятся к
  другим типам).
- **Результаты:** document IDs, типы и cosine scores отсутствуют: совпадений
  нет. Это ограничение данных, а не доказательство отсутствия превышений в
  исходной симуляции; Ground Truth не проверялся.
- **Provider и время:** 0 запросов, 0 tokens; embedding 0, поиск около
  `0.001`, total `465.282`. Provider не вызывался при известном пустом наборе.

### 4–5. Имя в русской словоформе и комбинированная фильтрация

Сценарии покрыты запросом №1, а не отдельными повторными измерениями.
Фактические запрос, разрешение «Захаровой» → DR-001, UTC bounds, тип,
количество документов, IDs, score и provider latency указаны в №1. Таким
образом подтверждены обе возможности без искусственного изменения корпуса.

### 6. Несколько водителей

- **Запрос:** «Покажи движение каждого водителя».
- **Окружение:** DEMO_Mixed; IDs приведены выше.
- **Водители:** структурно разрешены DR-001 Анастасия Захаров
  (`82de2e77-9587-50c1-aab5-53030dc17f9f`) и DR-002 Никита Воробьёв
  (`9aa6e8af-f5bc-51a5-9edf-c4cb06a7edf3`).
- **Фильтры:** оба UUID; `MOVEMENT_SEGMENT`; без date/quality ограничения;
  `top_k=100`.
- **Intent и количество:** `EXHAUSTIVE_EVIDENCE`; eligible 120, returned 100;
  присутствуют оба разрешённых driver identity. Полнота не гарантируется.
- **Представительные результаты:** `4de0aabe-6aff-527e-b543-8d8dcc500c49`
  (DR-001, движение 3,8 км за 4 минуты), distance `0.711404`, similarity
  `0.288596`; `def5e38e-050a-50df-b3bf-c975773885ae` (DR-001, 23,8 км за
  23 минуты), distance `0.713531`, similarity `0.286469`. В полной выдаче
  присутствуют документы обоих разрешённых водителей; чужих driver IDs и
  неверных типов не обнаружено.
- **Последний сохранённый provider замер:** 1 запрос, 0 retries, 14 tokens;
  `783.991 / 19.853 / 1477.004`.
- **Ограничение Top-K:** отдельный сравнительный запрос с `top_k=10` вернул
  документы только DR-001 при двух eligible водителях. Это показывает, что
  малая величина Top-K не гарантирует присутствие каждого водителя; нарушение
  metadata фильтра не выявлено. Provider: 1 запрос, 19 tokens;
  `440.578 / 10.397 / 1193.332`. Точная формулировка этого дополнительного
  запроса и расстояния в сохранённых результатах не сохранились.

Для восстановления метрик multi-driver был сделан дополнительный запрос:
один ответ API успешно вернулся, но локальная сериализация его вывода
завершилась ошибкой; provider usage и возможные retries этого вызова не
сохранились. Последующий замер выше успешен и сохранён. Итого для
multi-driver сценария было 4 provider-backed retrieval calls:
первоначальные `top_k=10` и `top_k=100`, дополнительный вызов с потерянной
локальной сериализацией и последний сохранённый вызов. Для трёх из них
сохранилось 47 tokens; usage четвёртого неизвестен. Все вызовы учтены в
provider budget.

### 7–8. Агрегация и корректный запрос без совпадений

- **Запрос агрегации:** «Сколько было возможных превышений скорости?».
- **Окружение:** DEMO_Speeding; IDs приведены выше.
- **Водитель/фильтр:** водитель не указан; effective type
  `POSSIBLE_SPEEDING`.
- **Intent и количество:** `STRUCTURED_AGGREGATION`; eligible 0, returned 0.
  Ответ явно содержит `guaranteed_complete=false` и предупреждение, что
  Top-K не является полной агрегацией/перечислением. Суммирование не
  реализовывалось.
- **Provider и время:** 0 запросов и 0 tokens; query embedding 0; total
  `557.906` ms. При пустом eligible set provider не вызывался.
- **Корректный запрос без совпадений:** live-запрос №3 завершился успешно
  (`COMPLETED`) с пустым результатом и нулём provider-запросов. Он же
  демонстрирует невозможность положительного speeding-примера на текущем
  опубликованном наборе. Это один фактический запрос, учтённый в обоих
  сценариях, а не два независимых измерения.

### 9. Неоднозначный водитель

- **Live-ограничение:** среди identity в существующих опубликованных
  корпусах не найдено подходящего неоднозначного имени для демонстрации без
  изменения данных.
- **Автоматизированный тест:** `test_ambiguous_driver_requires_clarification_before_database_or_provider_search`
  использует запрос «Водитель Руслан» и тестовые identity Руслан Макаров
  (DR-001) и Руслан Иванов (DR-002). Resolver возвращает `AMBIGUOUS` с двумя
  кандидатами; retrieval завершается `CLARIFICATION_REQUIRED`.
- **Окружение и фильтры:** только изолированный unit test с mocked Core и
  repository; live corpus/index и реальные eligible/returned counts
  неприменимы.
- **Provider/DB:** provider factory и `count_eligible_documents` не вызваны;
  provider requests/tokens и latency равны нулю/неприменимы.

### 10. Фильтр evidence quality

- **Запрос:** «Найди остановки водителя DR-001».
- **Окружение:** DEMO_Mixed; IDs приведены выше.
- **Водитель:** DR-001 Анастасия Захаров,
  `82de2e77-9587-50c1-aab5-53030dc17f9f`, разрешён.
- **Фильтры:** UUID водителя; `STOP_EVENT`; `HIGH`; временной фильтр отсутствует.
- **Intent и количество:** `SEMANTIC_EVIDENCE_LOOKUP`; eligible 21, returned 5.
- **Результаты:** `c00479d8-56b8-59b9-b58e-3f2550c462fb` — наблюдаемая
  GPS-остановка 44 минуты, `STOP_EVENT/HIGH`, distance `0.504496`, similarity
  `0.495504`; `43d77076-cc9b-5436-9220-c0a4dcefbef2` — 710 минут, также
  `STOP_EVENT/HIGH`, distance `0.505599`, similarity `0.494401`. Все результаты
  удовлетворяют driver/type/quality фильтрам.
- **Последний сохранённый provider замер:** 1 запрос, 0 retries, 13 tokens;
  `778.619 / 10.573 / 1401.537`.
- **Дополнительный замер:** этот сценарий был повторно вызван для сохранения
  cosine diagnostics; первоначальный live-вызов также сделал 1 запрос,
  сообщил 13 tokens и времена `573.325 / 10.352 / 1176.611`.

## Provider budget

- Два query embedding запроса были выполнены до финальной acceptance; их
  token usage в предыдущем отчёте не записан.
- В первой части этой acceptance выполнено 5 provider requests без retries,
  92 provider-reported tokens.
- Для восстановления потерянных локальных diagnostics выполнены ещё 3
  запроса: два multi-driver (у одного usage не сохранился) и один
  evidence-quality recapture (13 tokens).
- **Provider budget:** документировано минимум 10 запросов за Session 07.2:
  2 ранее + 8 provider-backed search calls в acceptance. Для одного
  multi-driver ответа usage не сохранился; при настроенном лимите в 2 retries
  фактическое общее число provider attempts ограничено сверху 12 из 20.
  Retries не зарегистрированы в сохранённых ответах. Из текущих 8 search
  calls известны 119 tokens; usage одного ответа неизвестен. Два более ранних
  запроса также не имеют записанного token usage. Эти неизвестные значения не
  объявляются нулевыми.
- Запросы с clarification и заведомо пустым eligible set provider не вызывали.

## PostgreSQL и pgvector

Проверки реальных SQL/vector операций выполнены на отдельной временной
PostgreSQL базе `rag_s072_pg_ab681bcf9353`, с отдельными тестовыми схемами и
синтетическими документами. Это не были демонстрационные таблицы. Временная
БД удалена после завершения теста; опубликованные corpora не изменялись.

| Поведение | Результат и тип проверки |
|---|---|
| Exact cosine ordering | PASS на PostgreSQL/pgvector: порядок `search_exact_cosine` совпал с независимым SQL `ORDER BY embedding <=> query_vector, document_id`. |
| Tie ordering | PASS: три одинаковых cosine distance вернулись в стабильном порядке UUID `…0005`, `…0006`, `…0007`. |
| Фильтры до Top-K | PASS: при `top_k=1` driver/type/quality фильтры дали документ DR-B, хотя глобально ближайший документ принадлежал исключённому водителю; eligible count равен 2. |
| Temporal overlap | PASS: для `[2026-01-05T00:00Z, 2026-01-06T00:00Z)` включены пересекающиеся интервалы и точка на начальной границе; интервал, завершившийся ровно на start, и точка на exclusive end исключены. |
| Пустой набор | PASS: неизвестный quality filter дал count 0 и пустую выдачу. |
| Изоляция тестовых схем | PASS: поиск во второй тестовой схеме не увидел корпус/документы первой схемы. |
| Stale/incompatible index | Проверено unit-тестом `test_index_validation_rejects_missing_stale_and_incompatible_indexes`: отклоняются устаревшая ревизия и несовместимые dimensions. Это не отдельная PostgreSQL проверка. |

Core PostgreSQL integration tests выполнены на отдельной disposable БД,
созданной тестовой конфигурацией; демонстрационные данные не использовались
для destructive testing. Все 3 Core integration tests прошли, включая
ограничение ролей. В [test_integration.py](../../components/core/tests/test_integration.py)
`SET ROLE` заменён на `SET LOCAL ROLE`, чтобы роль не переживала транзакцию
через pooled connection. Проверка разрешений на Ground Truth выполнялась
только в изолированных тестовых схемах без успешного чтения содержимого.

## Regression suites

| Компонент | Фактический результат |
|---|---|
| RAG | 40 passed; включает ambiguity/no-provider и stale/incompatible unit tests. |
| Core | 18 passed, 2 failed, 0 skipped. Изолированные PostgreSQL integration tests: 3 passed. |
| Analyzer | 61 passed. |
| Generator | 58 passed, 1 skipped. |

Оба падения Core — UI refresh assertions в `test_ui_refresh.py`, которые
ожидают строки пагинации `Showing 1–10 of` и `Showing 11–20 of` на свежей
пустой изолированной базе. Их не меняли: это не retrieval/data-boundary
дефект, а UI acceptance на пустом тестовом содержимом. Их статус остаётся
неуспешным, а не считается пройденным.

## Сохранность baseline и границы данных

| Опубликованный тест | Документы / векторы сейчас | Corpus checksum (совпадает с [baseline Session 07.1](./session-07.1.md)) | История embedding runs |
|---|---:|---|---:|
| DEMO_Mixed | 491 / 491 | `cd906d4af247a247df6aaddb5031b87affaaebdb73ac94846a0e361120763cf9` | 2 |
| DEMO_Speeding | 95 / 95 | `38dca7bb65bae6f2ad6e45740ac737f5ab42e8f78d95e800a54ae13f64deccb2` | 1 |
| DEMO_GPS_Failures | 184 / 184 | `5205fe82499948869f080afdd22c75c7a4688bcee87c657cc04ff95af12d3b16` | 1 |
| DEMO_Baseline | 6 / 6 | `abd75c541c366eab44803ac9143aa18825b067ba74bd03da801a21da9c275571` | 3 |
| **Итого** | **776 / 776** | 4 опубликованных неизменённых corpus checksums | **7** |

Повторная проверка подтвердила все четыре прежних embedding index IDs и
статус READY/current-compatible. Числа runs остались `2/1/1/3`; новые runs,
ingestion и re-embedding не создавались. Retrieval не сохранял query vectors
и не публиковал corpus/index данные. Текущие document/vector counts и
corpus-checksums совпадают с baseline.

Ограничение доказательства: исходный pre-acceptance vector-hash snapshot
содержал ошибочный schema ID для DEMO_GPS_Failures, поэтому не даёт полного
побайтового before/after сравнения всех четырёх индексов. Финальные read-only
vector fingerprints сняты, но без корректного исходного fingerprint для
этого корпуса строгая hash-equality проверка всех векторов не заявляется.
При этом ни один выполненный acceptance-запрос не запускал запись векторов,
а counts, corpus checksums, index IDs и история runs не изменились.

Ground Truth опубликованных DEMO-наборов не читался; ни один успешный запрос
RAG/Analyzer к Ground Truth не выполнялся. Проверка отрицательных grants
выполнена только в изолированном тесте. После acceptance все 6 Compose
сервисов проекта `rag-track-rag` были `healthy`, активных jobs было 0,
неистёкших leases было 0. Браузер, браузерная автоматизация и screenshots не
использовались.

## Ограничения и итог

- Положительный live possible-speeding результат недоступен: в существующем
  опубликованном DEMO_Speeding нет документов `POSSIBLE_SPEEDING`. Данные не
  модифицировались для искусственного успеха.
- Ambiguous-driver сценарий подтверждён только автоматизированным тестом:
  подходящего дублирующего имени в опубликованных DEMO identity directories
  не найдено.
- Для одного дополнительного multi-driver ответа локальный вывод метрик
  потерялся; provider request учтён, неизвестные tokens не домысливались.
- Два Core UI refresh теста остаются упавшими; остальные указанные результаты
  приведены фактически.
- Не измерялись и не заявляются Recall@K, Precision@K, MRR, answer accuracy
  или faithfulness. Ручная визуальная/accessibility приёмка остаётся за
  пользователем.

**Session 07.2 acceptance остановлена здесь. Session 07.3, tuning и
оптимизация не начинались.**
