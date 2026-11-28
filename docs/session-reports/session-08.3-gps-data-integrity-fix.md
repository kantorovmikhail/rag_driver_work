# Session 08.3 — GPS Data Integrity Fix

## Резюме

Session 08.3 подтвердил и исправил локальный дефект генератора GPS:
повторный отсчёт позиции по модулю в режиме `END_OF_ROUTE` мог подставлять
начало маршрута в точке завершения. Детерминированный replay для seed
`20260105`, short route и MODERATE/AGGRESSIVE profiles воспроизвел исходный
интервал:

- дистанция: `191219.87294530668 m`;
- время: `60 s`;
- полученная координатная разница точно совпала с диагностикой 08.2.

Исправление изменяет только выбор позиции на конечной точке для
`END_OF_ROUTE`; повторяемые режимы `END_TIME` и `TOTAL_DISTANCE_METERS`
сохраняют modulo-поведение.

Analyzer дополнительно классифицирует одиночный физически ненадёжный
displacement-интервал как `UNRELIABLE_DISPLACEMENT`. Existing isolated-return
GPS outlier detector не изменён.

## Подтверждённый дефект Generator

Проверенный путь:

1. Route snapshot short: Astana → Karaganda.
2. Длина маршрута: `215327.0305995637 m`.
3. Finish condition: `END_OF_ROUTE`.
4. При достижении конца маршрута обычный sampler использовал
   `total_traveled % route_length`.
5. Это могло дать остаток `0` вместо конечной точки маршрута в момент
   завершения и сформировать наблюдение в Astana.

Исправление:

- для `END_OF_ROUTE`, route position ограничивается
  `min(total_traveled, route_length)`;
- обычный sampler и position lookup используют одинаковый endpoint-safe
  алгоритм;
- terminal endpoint sampling также остаётся на конечной точке;
- replay seed больше не содержит interval >150 km.

Это локальный дефект route traversal, не GPS failure и не hidden anomaly.

## Версии

- Generator simulation: `1.1.0` → `1.2.0`
- Generator app: `1.0.0` → `1.2.0`
- Analyzer: `0.1.0` → `0.2.0`
- Movement detector: `1.0.0` → `1.1.0`

Исторические Corpus, embeddings и run records не переписываются.
Chunking strategy IDs остаются:

- `hierarchical-baseline` 1.0.0;
- `hierarchical-enriched` 1.0.0.

## Исправление Analyzer

Использован существующий `outlier_detection.suspicious_speed_kmh`,
по умолчанию `150 km/h`. Интервал считается ненадёжным, если:

- вычисленная displacement speed ≥ 150 km/h;
- интервал не является уже gap или isolated-return outlier interval.

Для нового анализа:

- interval.speed = `None` для reliability calculations;
- interval = `UNRELIABLE_DISPLACEMENT`;
- `usable_for_statistics = false`;
- elapsed time попадает в
  `unknown_or_unreliable_duration_seconds`;
- distance не суммируется в movement distance;
- interval не попадает в movement duration;
- interval не влияет на average или maximum reliable speed;
- movement events/temporal/trip/daily/period aggregation разрываются на
  надёжные интервалы до и после исключённого segment;
- interval не передаётся geographic possible-speeding detector;
- raw GPS observations не изменяются.

Existing outlier detector сохранил прежние requirements:
два adjacent suspicious intervals, large jump и return evidence.

## Поведение для 191 km интервала

Для replay sequence 49.81977195/73.09678323 →
49.81183204/73.10235387 → 51.16936925/71.44905144:

- elapsed: 60 seconds;
- геодезическая дистанция: около `190.95–191.22 km`;
- interval: unreliable;
- event gap: не создаётся;
- individual observation: не классифицируется как GPS outlier;
- possible speeding: не создаётся;
- total movement distance: не содержит interval distance;
- trip/daily/period summaries: interval distance исключается;
- valid adjacent movement: сохраняется по отдельности.

Причина дефекта подтверждена как Endpoint restart/route sampling defect.

## Generator regression coverage

Полный Generator suite:

- `59 passed`;
- `1 skipped`;
- без failures.

Добавлены/проверены:

- deterministic replay fixed seed;
- endpoint position equals route endpoint;
- route completion;
- no endpoint → route-start observation;
- timestamp strictness;
- existing reproducibility test;
- existing intentional anomaly, GPS failure and speed tests остаются в suite.

## Analyzer regression coverage

Полный Analyzer suite:

- `68 passed`;
- `1 warning`;
- без failures.

Покрыты:

- ordinary movement;
- plausible GPS-derived speed;
- existing jump-and-return outlier;
- single extreme displacement;
- exact 190.95/191.22 km 60-second case;
- valid movement before/after;
- reliable distance and speed exclusions;
- unknown/unreliable time;
- no possible speeding;
- geographic and temporal reliability filters.

## RAG regression coverage

Полный RAG suite:

- `94 passed`;
- один DeprecationWarning;
- без failures.

Paid OpenAI calls не выполнялись.

## Semantic chunks

Шаблоны обоих chunking strategies не изменялись. Скорость и дистанция enriched
documents теперь используют корректные reliable interval inputs. Нет
изменений версии baseline/enriched strategy.

Исторический FINAL_ENV:

- revision: 2;
- observations: 1801;
- corpus:
  `25febf16-5ff4-5d35-9a3a-c9e19b3752a2`;
- baseline chunking:
  `hierarchical-baseline` 1.0.0;
- documents: 72;
- READY embedding index:
  `9413aa69-411e-5813-a52b-c65f9815753e`.

Эти объекты не были регенерированы и не переписаны.

## Docker

Rebuilt only:

- Generator;
- Analyzer.

Оба контейнера healthy.

Проверенные image IDs:

- Generator:
  `sha256:a6bd8d463160ba15fdca5b4ffc6afd82431b0d93f0db348b1da46ef312362f0f`;
- Analyzer:
  `sha256:f73527bac4530fb2af7da808666a76866f3e9a4aebec072949e967bc17de5d44`.

Все шесть сервисов stable project `rag-track-rag` remain running:

- Core;
- Generator;
- Analyzer;
- RAG;
- PostgreSQL;
- Valhalla routing.

Volumes, revision 2 corpus и READY index не удалялись или пересоздавались.

## Ручное принятие

Перед final demonstration:

1. Запустить новое детерминированное generation из UI или API.
2. Проверить отсутствующее появление Astana сразу после Karaganda-endpoint
   для short route.
3. Запустить новый Analyzer analysis с owner-selected strategy.
4. Проверить movement metrics и evidence limitations.
5. Не публиковать и не регенерировать embeddings до acceptance.
