# Session 06.2 — Driver Identity and Enriched Analysis

## Summary

Implemented Core-owned synthetic driver identities and optional Analyzer
semantic enrichment. Driver names are deterministic fictional Cyrillic names
derived from driver UUIDs; Core allocates unique, monotonically increasing
`DR-` codes. The migration backfills only recognized `Synthetic Driver N`
placeholders. Other records are not assigned invented identities.

The Core driver-directory endpoint is scoped to one test environment. Analyzer
can consume that directory as a separate enrichment input; raw GPS detection
remains independent of identity. Identity snapshot, raw-observation,
configuration, base-result, and semantic-corpus checksums are distinct.
The identity work was followed by completion of the original geographic,
temporal, and semantic-chunking objectives; results are recorded below.

## Live deployment and preservation

Before deployment, active generation jobs and valid test-lock leases were
checked and none were present. The `rag-track-rag` Compose project was
recreated with `docker compose down --remove-orphans` and
`docker compose up -d --build --force-recreate --remove-orphans`. The named
volumes were preserved; `down -v` was not used.

After startup, Core, Generator, PostgreSQL, and routing all reported healthy.
Core and Generator readiness endpoints and the routing status endpoint
responded successfully. Core readiness reported database and migrations ready.

All four live demo environments remained `READY` at revision 1. Their counts
match the pre-deployment baseline:

| Environment | Drivers | Observations | Ground-truth events | Generation runs |
|---|---:|---:|---:|---:|
| `DEMO_Baseline` | 1 | 182 | 7 | 1 |
| `DEMO_GPS_Failures` | 2 | 4,418 | 164 | 1 |
| `DEMO_Speeding` | 2 | 12,813 | 170 | 1 |
| `DEMO_Mixed` | 3 | 23,754 | 504 | 1 |

Driver UUID sets also match the Session 06.1 report. No demo data was
regenerated. The ground-truth counts above came from the Core statistics
endpoint; ground-truth event contents were not read.

The aggregate checksum for all 20 Session 06.1 analysis-baseline files was
recomputed using the same command recorded before deployment:

```text
find data/scenarios/analysis_baselines -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum
2359c55a2827cca6e45e68e91d81d627ca5bf8e450d6b81cff19dad2ba8a758c
```

### Raw observation checksum note

The pre-deployment raw-observation checksums recorded during this session were:

| Environment | Recorded before deployment |
|---|---|
| `DEMO_Baseline` | `714fe41891e294dc8c6de0972c8a041ddb805a4527e5af23e46214dca1ca25ad` |
| `DEMO_GPS_Failures` | `153291233d3b73bafa8f6effdc921073da89c1d80b77a9d19f48d3794facd6d2` |
| `DEMO_Speeding` | `08f06b6f9840b05987b037a1d219517aa6861fe322c0f82b0875b9b7439b6360` |
| `DEMO_Mixed` | `58c43b86a12e35943b69bda5092cb4f930ee0a11d47515f3402fd5b9247f81ea` |

Post-deployment, the authorized Analyzer role read only
`driver_id`, `recorded_at`, `latitude`, and `longitude` in a read-only
transaction. The following independent hashes use sorted canonical JSON
records, UTC `recorded_at` values in `+00:00` ISO format, and latitude/longitude
as decimal strings:

| Environment | Post-deployment hash |
|---|---|
| `DEMO_Baseline` | `65ccd66c2e93aa06bccc07f8a9ea56286baec106e0f2ced1526317b907f50abf` |
| `DEMO_GPS_Failures` | `a5d118c9e946f6b0f64da598b333a4d1afbc96ca906949c79d6784dc83edb573` |
| `DEMO_Speeding` | `bbcd3d05dd35afc3e0af8b958db70fc9651be60f943edbac5950575e5537f34c` |
| `DEMO_Mixed` | `7205e46a14c871f02fda4947222cf735e784b92a88c95aa3863c6df82f0804b2` |

These preliminary hashes use a timestamp serialization different from the
Session 06.1 Analyzer input manifests and are not compared as equivalent
checksums. The exact canonical Session 06.1 procedure was subsequently
reapplied to the restricted raw export; its matching results are recorded in
the completion section below.

## Assigned identities

The Core endpoint `GET /api/v1/tests/{test_id}/drivers` returned these
identities after migration:

| Environment | Driver UUID | Display name | Code |
|---|---|---|---|
| `DEMO_Baseline` | `fa5a8d1f-4c0b-50a3-af58-9b3db4be01e5` | Анастасия Андреев | `DR-001` |
| `DEMO_GPS_Failures` | `413ca305-57e9-5c81-8475-023a5821d388` | Алия Захаров | `DR-001` |
| `DEMO_GPS_Failures` | `dfad307b-1895-5941-9ba9-b5fd36edd222` | Олжас Есенов | `DR-002` |
| `DEMO_Speeding` | `55a868d5-35fd-5d36-ae45-bf7621cfb72b` | Руслан Макаров | `DR-001` |
| `DEMO_Speeding` | `746c2a3d-c5f2-5cfa-a4e1-e41c6cc72a57` | Тимур Ахметов | `DR-002` |
| `DEMO_Mixed` | `82de2e77-9587-50c1-aab5-53030dc17f9f` | Анастасия Захаров | `DR-001` |
| `DEMO_Mixed` | `9aa6e8af-f5bc-51a5-9edf-c4cb06a7edf3` | Никита Воробьёв | `DR-002` |
| `DEMO_Mixed` | `9b297e0f-65b8-528d-80cd-0629f9f4d772` | Кирилл Каримов | `DR-003` |

Codes are scoped per test environment. The synthetic identities are fictional
and deterministic; they are not sourced from real-person records.

## Access boundary and verification

The live `analyzer` role was used in a read-only transaction. It had `SELECT`
on `users` and `location_history`; `has_table_privilege` confirmed no `SELECT`
on `ground_truth_events` or `generation_runs`. Raw observations were read
through this scoped role, not the Core administrator role.

Pre-deployment targeted verification:

| Check | Result |
|---|---|
| Core tests | 8 passed |
| Generator/simulation tests | 36 passed |
| Analyzer semantic/pipeline/contract tests | 16 passed |
| Core and Generator OpenAPI specs | Valid |
| Semantic JSON Schemas and example | Valid |
| Core, Generator, PostgreSQL, routing readiness after deployment | Healthy |
| Demo revisions, counts, and driver UUID sets | Match pre-deployment |
| Session 06.1 aggregate artifact checksum | Exact match |
| Raw-observation checksum equality | Not verified; see note above |

At the identity-only checkpoint, the Analyzer was not part of the Compose
deployment and no enriched corpus had been generated. The completed
follow-up below supersedes that checkpoint status; it does not add an Analyzer
service, REST API, persistent result store, job orchestration, embeddings, or
RAG.

## Original Session 06.2 completion

### Geographic enrichment and evidence boundaries

Implemented the replaceable `GeographicEnrichmentProvider` and baseline
Valhalla `trace_attributes` provider. It sends bounded batches of at most 250
observations and splits reliable traces at 100 km. Sequences are segmented
before matching at observation gaps and unreliable/outlier intervals; no
provider request bridges those intervals. Cache keys include provider/version,
the request payload, and the Kazakhstan PBF checksum. The existing PBF and
road graph were reused; no map download or graph rebuild was performed.

The local Valhalla 3.9.3 service at `127.0.0.1:8002` was checked with an
uncached live `trace_attributes` request. It returned 10 road edges, two
matched points, and confidence 1.0. Matched intervals retain confidence,
snap-distance quality, road references, OSM way IDs, names, and classifications.
OSM way tags are read from the existing independent SQLite index, with missing
tags cached separately by PBF checksum.

Explicit `maxspeed:hgv`/`maxspeed` OSM tags are kept distinct from Valhalla's
modeled `speed` and `speed_limit` fields. Only a parsed, explicit OSM speed
limit can support `POSSIBLE_SPEEDING`; the baseline requires reliable matches,
two consecutive intervals, and estimated displacement speed more than 5 km/h
above the limit. The event remains an estimated signal, never verified legal
speeding. No educational policy limit was substituted for an unknown OSM tag.
Conditional maxspeed schedules are not evaluated.

The approved Kazakhstan PBF also contains OSM administrative polygons. A
checksum-keyed boundary index was built from the existing PBF and road graph;
it contains 376 usable named settlement-associated polygons. Stops classified
inside one of these polygons emit `CITY_VISIT` with the OSM relation reference.
Where a matching polygon is unavailable, settlement-node proximity within
25 km is retained as `CITY_PROXIMITY`, never presented as boundary entry.
Boundary membership is inferred from estimated GPS coordinates. A GPS stop is
not described as verified driver rest. Unknown geographic attributes remain
unknown. The boundary extractor is versioned as `osm-boundaries:1.0.0`;
geographic enrichment is `1.1.0`.

The current artifacts contain 34 explicit provider errors: eight for
`DEMO_GPS_Failures`, four for `DEMO_Speeding`, and 22 for `DEMO_Mixed`.
Each failed validation of the required Valhalla `edges` and `matched_points`
arrays. Without complete matched-point evidence the response cannot establish
per-observation snap distance, so those intervals were not counted as reliable
matches or used to assert speeding. No such error occurred for
`DEMO_Baseline`. This is a coverage limitation, not a successful match
fallback.

### Temporal aggregation and semantic chunking

Added inferred-trip segmentation using the configurable 120-minute
long-observed-stop threshold, daily summaries in `Asia/Almaty`, and
driver-period summaries. Durations are split at local midnight; unknown time
remains separately accounted. Geographic and speeding events are overlays and
do not add duration to the base timeline. Stops remain observed stops, not
verified rest.

The replaceable `ChunkingStrategy` has a deterministic hierarchical baseline.
It emits event, geographic-overlay, trip, day, and driver-period documents
only where corresponding analysis results exist. Parent links follow the
immediate hierarchy (event → trip → day → driver period). Templates are
deterministic and use no LLM. Documents contain the actual synthetic identity,
code and UUID, historical timestamps, estimated measurements, evidence
limitations, source event/interval references, algorithm/provider/strategy
versions, and identity snapshot checksum. The corpus checksum is recorded in
the corpus manifest and enrichment metadata; it is not embedded in each
document because that would make its digest self-referential. Geographic
documents also include the independent OSM PBF checksum. A multi-interval
speeding event reports speed and limit from the same constituent interval. No
`GPS_OUTLIER` document was emitted because none was present in the actual
analysis result.

### Restricted input and data preservation

The four datasets were exported in read-only transactions after
`SET LOCAL ROLE analyzer`; the export queried only `driver_id`, `recorded_at`,
`latitude`, and `longitude` from `location_history`. Raw CSV files existed
only in a temporary directory for CLI processing and were removed afterward.
The scoped role was confirmed in the export output. No Generator route
snapshots, generated route paths, `ground_truth_events`, simulator speed,
hidden anomaly schedules, or privileged simulation configuration were read.

The initial post-deployment checksums above differed because they omitted the
Session 06.1 six-digit fractional-second timestamp serialization. The
preserved Session 06.1 `analysis-manifest.json` checksums were then reproduced
using the existing Analyzer `_canonical_raw_record` / `_stable_hash`
algorithm, sorting canonical records and representing UTC timestamps as
`2026-01-05T00:01:00.000000+00:00`. All four exact checksums matched. The
reprocessed enriched `analysis-manifest.json` files
now carry those same canonical checksums:

| Environment | Revision | Raw observations | Session 06.1 / enriched input checksum | Identity snapshot checksum |
|---|---:|---:|---|---|
| `DEMO_Baseline` | 1 | 182 | `b51c2d22f24bf11f6c3d520bcf310ecd4fd2f1bbb6ef57ff04b4790ba8f70232` | `b64bf400b68bc393cacfce79e02decf53c5f6f06e65c0b19194bfb58ef51fc5f` |
| `DEMO_GPS_Failures` | 1 | 4,418 | `c468aa4163d3d3c6419b656b25e124ed626788f519a344a238b186ee954a3803` | `abc475293c52412545a51e2bcd9c011f956474174f1a737dfa963cf366abe395` |
| `DEMO_Speeding` | 1 | 12,813 | `adccdfdf0322962667736236ee74251c505181c9cc66a5aadcc43133622aff81` | `0d9c0c5edc38a2d5e88c7ecac7204b16e77cae4af441b2b1bb0af178575de37c` |
| `DEMO_Mixed` | 1 | 23,754 | `dce733bc168e4106d6cd8cb8104879d738c03f47df497ccdc908bb72301d7461` | `c84586bde0be089ad79da0d561e3a8a91a8e48dbe491c50e566168bd2d773320` |

This confirms raw-observation checksum equality under the canonical Analyzer
algorithm. Demo revisions, counts, driver UUIDs, identity snapshot checksums,
and Session 06.1 baseline artifacts remain unchanged. The aggregate checksum
of `data/scenarios/analysis_baselines` remains
`2359c55a2827cca6e45e68e91d81d627ca5bf8e450d6b81cff19dad2ba8a758c`.

### Results and operational measurements

Results and corpora are stored separately under
`data/scenarios/analysis_enriched/<DEMO>/revision-1/`. Counts below are
computed from actual emitted documents. Speed-limit coverage is the fraction
of matched intervals with parsed explicit OSM limits; place coverage is the
fraction of raw observations with a nearby named settlement reference.
Boundary observations count GPS observations classified inside an indexed
administrative polygon. Event counts distinguish possible speeding, boundary
visits, and settlement-node proximity.

| Dataset | Matched / eligible | Match coverage | Explicit OSM limit coverage | Place coverage | Boundary observations | Speeding / visits / proximity | Trips / days / periods | Documents | Est. tokens min–max / total | Processing seconds | Cache hits / provider errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `DEMO_Baseline` | 167 / 181 | 92.27% | 94.01% | 100.00% | 20 | 0 / 0 / 1 | 1 / 1 / 1 | 7 | 45–85 / 391 | 0.148 | 3 / 0 |
| `DEMO_GPS_Failures` | 2,690 / 4,367 | 61.60% | 52.79% | 100.00% | 149 | 0 / 1 / 13 | 51 / 6 / 2 | 198 | 40–84 / 9,646 | 1.497 | 60 / 8 |
| `DEMO_Speeding` | 5,977 / 12,811 | 46.66% | 54.59% | 100.00% | 2,721 | 15 / 3 / 36 | 7 / 6 / 2 | 149 | 42–87 / 8,610 | 3.062 | 59 / 4 |
| `DEMO_Mixed` | 8,719 / 23,676 | 36.83% | 64.73% | 92.11% | 407 | 6 / 5 / 86 | 104 / 25 / 3 | 588 | 41–90 / 31,259 | 6.389 | 193 / 22 |

The last reproducible pipeline pass used the versioned trace cache (zero
network requests and the listed cache hits). An additional fresh uncached
Valhalla integration trace passed as described above. Estimated token counts
are deterministic byte-length estimates, not tokenizer measurements.

Document counts by type:

| Dataset | Counts |
|---|---|
| `DEMO_Baseline` | `MOVEMENT_SEGMENT` 2, `STOP_EVENT` 1, `CITY_PROXIMITY` 1, `TRIP_SUMMARY` 1, `DAILY_SUMMARY` 1, `DRIVER_PERIOD_SUMMARY` 1 |
| `DEMO_GPS_Failures` | `MOVEMENT_SEGMENT` 62, `STOP_EVENT` 14, `OBSERVATION_GAP` 49, `CITY_VISIT` 1, `CITY_PROXIMITY` 13, `TRIP_SUMMARY` 51, `DAILY_SUMMARY` 6, `DRIVER_PERIOD_SUMMARY` 2 |
| `DEMO_Speeding` | `MOVEMENT_SEGMENT` 41, `STOP_EVENT` 39, `POSSIBLE_SPEEDING` 15, `CITY_VISIT` 3, `CITY_PROXIMITY` 36, `TRIP_SUMMARY` 7, `DAILY_SUMMARY` 6, `DRIVER_PERIOD_SUMMARY` 2 |
| `DEMO_Mixed` | `MOVEMENT_SEGMENT` 182, `STOP_EVENT` 102, `OBSERVATION_GAP` 75, `POSSIBLE_SPEEDING` 6, `CITY_VISIT` 5, `CITY_PROXIMITY` 86, `TRIP_SUMMARY` 104, `DAILY_SUMMARY` 25, `DRIVER_PERIOD_SUMMARY` 3 |

Final corpus checksums:

| Dataset | Corpus checksum |
|---|---|
| `DEMO_Baseline` | `145dbf90a72da383dbc362b1b6d02711f1623ea42e345ff764d3ed6f0fe9c66b` |
| `DEMO_GPS_Failures` | `ee8b788e0c473574724534fe8a30add1e7e55782a886f2015cba7dcc21d17e12` |
| `DEMO_Speeding` | `39f8394657a26a42efe91ae74c8e09671226480ea3b8466ed9965b32fe8f76a0` |
| `DEMO_Mixed` | `78bbc5a6bdc2f458063165541df8136615d5cc09fa948d63984d83f202c1bab2` |

### Representative generated documents

The following are literal content fields from the final generated corpora,
with their actual synthetic identities and driver codes:

| Type | Dataset / identity | Generated content |
|---|---|---|
| `MOVEMENT_SEGMENT` | `DEMO_Baseline` — Анастасия Андреев, `DR-001` | “Driver DR-001 — Анастасия Андреев travelled an estimated 119.5 km over 94 minutes on 2026-01-05 (from 2026-01-05T00:01:00+00:00 through 2026-01-05T01:35:00+00:00).” |
| `STOP_EVENT` | `DEMO_Baseline` — Анастасия Андреев, `DR-001` | “Driver DR-001 — Анастасия Андреев had an observed GPS stop lasting 13 minutes on 2026-01-05 (from 2026-01-05T01:35:00+00:00 through 2026-01-05T01:48:00+00:00).” |
| `OBSERVATION_GAP` | `DEMO_GPS_Failures` — Алия Захаров, `DR-001` | “Driver DR-001 — Алия Захаров had a 16-minute GPS observation gap on 2026-01-05 (from 2026-01-05T00:58:00+00:00 through 2026-01-05T01:13:30+00:00).” |
| `POSSIBLE_SPEEDING` | `DEMO_Speeding` — Руслан Макаров, `DR-001` | “Driver DR-001 — Руслан Макаров had an estimated GPS displacement speed of 80.1 km/h on an OSM road with an explicit reference speed limit of 60.0 km/h from 2026-01-05T01:49:00+00:00 through 2026-01-05T01:50:30+00:00. This is a possible-speeding signal, not a verified legal violation.” |
| `CITY_VISIT` | `DEMO_GPS_Failures` — Олжас Есенов, `DR-002` | “Driver DR-002 — Олжас Есенов had an observed GPS stop inside the OSM administrative boundary for Астана (city) from 2026-01-07T07:30:00+00:00 through 2026-01-07T07:37:00+00:00. This boundary classification is based on estimated GPS coordinates.” |
| `CITY_PROXIMITY` | `DEMO_Baseline` — Анастасия Андреев, `DR-001` | “Driver DR-001 — Анастасия Андреев had an observed GPS stop near the OSM settlement Батпакты (village), approximately 2.4 km from the settlement node. The observed stop occurred from 2026-01-05T01:35:00+00:00 through 2026-01-05T01:48:00+00:00. This indicates proximity, not entry into an administrative boundary.” |
| `TRIP_SUMMARY` | `DEMO_Baseline` — Анастасия Андреев, `DR-001` | “Inferred trip for driver DR-001 — Анастасия Андреев from 2026-01-05T00:01:00+00:00 to 2026-01-05T03:01:09+00:00: 180 minutes and an estimated 213.0 km of observed movement. Trip boundaries are inferred from GPS evidence.” |
| `DAILY_SUMMARY` | `DEMO_Baseline` — Анастасия Андреев, `DR-001` | “Daily GPS summary for driver DR-001 — Анастасия Андреев on 2026-01-05: 3.00 observed hours and an estimated 213.0 km of movement, with unknown time kept separate from movement, stops, and gaps.” |
| `DRIVER_PERIOD_SUMMARY` | `DEMO_Baseline` — Анастасия Андреев, `DR-001` | “Driver-period summary for DR-001 — Анастасия Андреев from 2026-01-05T00:01:00+00:00 to 2026-01-05T03:01:09+00:00: 3.00 observed hours and an estimated 213.0 km of movement. Observed stops are not verified rest.” |

`contracts/examples/semantic-document.json` is also based on an actual emitted
`POSSIBLE_SPEEDING` document and includes its geographic provenance.

### Determinism, contracts, and verification

Each dataset was rebuilt a second time from the same restricted raw input,
driver-directory revision, and geographic cache. For all four, the JSONL
document bytes and corpus checksum were identical to the first final build.
The identity snapshot checksums also remained unchanged.

Verification performed:

| Check | Result |
|---|---|
| Analyzer unit, integration, and schema tests | 53 passed |
| Formal schema validation of emitted semantic documents | 942 documents passed |
| Formal schema validation of corpus manifests and enrichment metadata | 8 manifests passed |
| `contracts/examples/semantic-document.json` schema validation | Passed |
| Live uncached Valhalla trace-attributes request | Passed: 10 edges, 2 matched points, confidence 1.0 |
| Deterministic second build | Exact document-byte and corpus-checksum match for all four datasets |
| Session 06.1 canonical input checksum comparison | Exact match for all four datasets |
| Session 06.1 baseline artifact aggregate checksum | Exact match |
| Demo revisions, row counts, and identity snapshot checksums | Preserved |
| Docker container restart | Not performed |

### Remaining limitations

Map matching is partial, especially for `DEMO_Mixed`; intervals without
adequate matched-point evidence remain unmatched. The 34 incomplete Valhalla
responses are explicitly surfaced and not repaired with a speculative snap.
Only 376 named settlement-associated polygons were available in the boundary
index; other settlements rely on the explicit node-proximity fallback.
Conditional speed-limit schedules are not evaluated; GPS displacement speed
and OSM tags do not establish legal compliance. There are no `GPS_OUTLIER`
documents in the actual results. Analyzer UI/API, persistent
result storage, orchestration, embeddings, vector retrieval, LLM/RAG, and
Evaluation remain out of scope. Session 06.3 was not started.
