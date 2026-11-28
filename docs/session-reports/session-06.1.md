# Session 06.1 — Independent GPS Analysis Engine

## Summary

Implemented a standalone, deterministic GPS analysis engine and CLI for raw
observations only. It validates and UTC-normalizes input, calculates WGS84
geodesic intervals, estimates each driver's observed sampling cadence, detects
observation gaps, conservative isolated-return coordinate outliers, bounded
stops, and contiguous movement, then accounts for all remaining time as
UNKNOWN/unreliable. Events include deterministic IDs, typed attributes,
qualitative evidence, source observation references, and detector versions.

The original `location_history` source and all demo revisions remain unchanged.
No Generator model, ground truth, generation configuration, route snapshot,
privileged validation report, Evaluation labels, Core API data adapter, HTTP
service, migration, or semantic chunking was added. Session 06.2 was not
started.

## Architecture and baseline decisions

- The engine is independent of PostgreSQL, Core, Generator, FastAPI, and
  Evaluation. `AnalysisEngine.analyze(observations, context)` accepts exactly
  the four source fields plus optional test ID/revision context.
- Invalid observations and duplicate timestamp rows are reported and excluded.
  The file adapter orders per-driver input and reports any reordering.
- Sampling uses the median positive interval per driver. Reliability is HIGH
  for at least 20 intervals, MEDIUM for 5–19, LOW for 1–4, and UNKNOWN with no
  intervals. The interquartile range is reported as variability.
- WGS84 distance is displacement between samples; speed is displacement divided
  by elapsed time. Gaps and probable-outlier intervals have no published
  interval movement speed and are excluded from movement totals.
- Gap threshold is `max(minimum_gap_seconds, median_interval_seconds *
  median_interval_multiplier)`; equality is not a gap.
- Stops use a fixed first-observation anchor, radius, observation count, and
  duration. Both stop boundaries are flagged uncertain; a stop does not prove a
  driver rest period.
- A GPS outlier requires two adjacent intervals over the suspicious-speed
  threshold, a sufficiently large jump, and a return within the configured
  radius. High speed alone creates only a review warning.
- Primary timeline precedence is gap, unreliable outlier intervals, stop,
  movement, then UNKNOWN. Horizon accounting is checked at runtime and
  reconciles movement + stop + gap + unknown/unreliable time.
- Sampling, gap, outlier, stop, and movement strategies are replaceable
  protocols with one baseline implementation each.
- Canonical JSON uses sorted keys, compact separators, UTF-8, and rejects
  non-finite numbers. SHA-256 is used for config/input/result checksums;
  UUIDv5 event identifiers use canonical identity plus detector version.
  Execution timing is excluded from semantic result checksums.

Baseline values are in
[`components/analyzer/config/analysis-baseline.yaml`](../../components/analyzer/config/analysis-baseline.yaml)
and formal ranges are in
[`contracts/schemas/analysis-config.schema.json`](../../contracts/schemas/analysis-config.schema.json):

| Parameter | Baseline |
|---|---:|
| Sampling estimator | median |
| Minimum observation gap | 180 s |
| Gap cadence multiplier | 3.0 |
| Stop radius | 50 m |
| Stop minimum duration | 300 s |
| Stop minimum observations | 3 |
| Movement minimum speed | 5 km/h |
| Movement minimum duration | 60 s |
| Suspicious interval speed | 150 km/h |
| Outlier minimum jump | 200 m |
| Outlier return radius | 100 m |

`Asia/Almaty` is recorded as analysis timezone. Parsed timestamp values are
normalized to UTC; the source observations remain unchanged.

## Event and evidence output

Event types are `MOVEMENT`, `STOP`, `OBSERVATION_GAP`, and `GPS_OUTLIER`.
Unknown intervals are represented in interval diagnostics and per-driver
statistics, not emitted as event types. Event attributes are typed per event.
Evidence includes source input indexes/timestamps, observation count, the rule,
and limitations without copying a long raw coordinate sequence.

Evidence-quality criteria:

- HIGH: directly measured observation gap; stop with at least two observations
  beyond minimum and at least twice minimum duration; or movement segment with
  at least 20 observation intervals.
- MEDIUM: detector criteria are met but the HIGH criteria do not apply. The
  conservative outlier detector always reports MEDIUM.
- LOW: reserved for limited/ambiguous evidence; the baseline does not emit a
  detected event at LOW quality.
- UNKNOWN: no sufficient usable interval evidence.

These are qualitative support levels, not probabilities or statements about
driver intent.

## Versions and files

- Analyzer: `0.1.0`
- Configuration schema: `1.0.0`
- Event schema: `1.0.0`
- Sampling: `median-positive-observation-interval` `1.0.0`
- Gap: `minimum-or-median-multiplier-gap` `1.0.0`
- Outlier: `isolated-return-coordinate-outlier` `1.0.0`
- Stop: `fixed-anchor-radius-stop` `1.0.0`
- Movement: `minimum-speed-contiguous-movement` `1.0.0`

Created the engine models, config, pipeline, detector interfaces and
implementations, WGS84 helpers, exporters, CLI, package metadata, baseline
config, tests, JSON Schemas, examples, tuning plan, and this report. Updated the
Analyzer input contract, implementation plan, repository/data/demo documentation,
and Analyzer README.

The CLI emits `events.jsonl`, `driver-statistics.json`,
`dataset-statistics.json`, `analysis-manifest.json`, and
`data-quality-report.json`; `--include-intervals` adds `intervals.jsonl`.
Non-empty output directories are protected by default. Exit `0` means no input
validation errors, exit `1` means results were exported with invalid records,
and exit `2` means a CLI/config/input parse error.

## Ground-truth isolation and read-only demo verification

Before analysis, the four Core statistics endpoints reported revision 1 and raw
row counts shown below. The database `analyzer` role had SELECT on only
`users` and `location_history` among the authorized tables; checks confirmed it
could not SELECT `ground_truth_events` or `generation_runs`. Raw counts were
queried again after analysis and revisions/counts remained unchanged.

For smoke verification, the configured database client entered `SET ROLE
analyzer` and a `BEGIN READ ONLY` transaction, then selected only
`driver_id`, `recorded_at`, `latitude`, and `longitude`. It exported all rows,
ordered by driver and timestamp, as UTC ISO 8601 CSV. The engine received those
files and no database credentials. No bounded GPS visualization endpoint was
used. Ground truth and privileged audit reports were not queried or supplied
to analysis.

### Dataset-level results

All four datasets used the same effective configuration hash:
`329a8f825eb36a63f81b4e344a721f65c31d8e245accc8b721cd503e9a6716ab`.
Each data-quality report contained zero invalid records and zero warnings.
Event counts are detector outputs only and are not Precision/Recall/F1 scores.

| Dataset | Revision | Drivers | Raw observations | MOVEMENT | STOP | GAP | OUTLIER | Engine seconds | CLI wall s / peak RSS KB | Input SHA-256 | Semantic SHA-256 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| `DEMO_Baseline` | 1 | 1 | 182 | 2 | 1 | 0 | 0 | 0.003258 | 0.18 / 50,000 | `b51c2d22f24bf11f6c3d520bcf310ecd4fd2f1bbb6ef57ff04b4790ba8f70232` | `73d378059891c8c20d3882f7389d0c46111bffa715d24251338f9a50facdcbb5` |
| `DEMO_GPS_Failures` | 1 | 2 | 4,418 | 62 | 14 | 49 | 0 | 0.080446 | 0.28 / 65,400 | `c468aa4163d3d3c6419b656b25e124ed626788f519a344a238b186ee954a3803` | `1ea6eb04c9219fd03648121a9c27f6d75572748f72d257672b64a2d1778ce34e` |
| `DEMO_Speeding` | 1 | 2 | 12,813 | 41 | 39 | 0 | 0 | 0.202546 | 0.41 / 94,340 | `adccdfdf0322962667736236ee74251c505181c9cc66a5aadcc43133622aff81` | `c3af1f7c31ab3dd8e9172edd06741fde5085ddf0835d918aa529f0be00f35d95` |
| `DEMO_Mixed` | 1 | 3 | 23,754 | 182 | 102 | 75 | 0 | 0.397820 | 0.62 / 134,008 | `dce733bc168e4106d6cd8cb8104879d738c03f47df497ccdc908bb72301d7461` | `eb076612075169dce91da8d4164bdb86a37e4c74e63b4f58137e880302ec8717` |

Times are seconds; RSS is an approximate Linux process peak in KB. Engine
duration is measured inside analysis; CLI wall time includes interpreter
startup, input reading, and result writing. PostgreSQL export and output writing
were not separately timed. These are operational observations, not a
performance comparison.

### Per-driver baseline statistics

Duration columns are observed seconds. Distance is estimated displacement for
movement-classified intervals only; it is not road distance.

| Dataset | Driver ID | Observations | Cadence s | Movement s | Stop s | Gap s | Unknown s | Movement distance km | M / S / G / O |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `DEMO_Baseline` | `fa5a8d1f-4c0b-50a3-af58-9b3db4be01e5` | 182 | 60 | 10,029 | 780 | 0 | 0 | 213.0 | 2 / 1 / 0 / 0 |
| `DEMO_GPS_Failures` | `413ca305-57e9-5c81-8475-023a5821d388` | 1,673 | 30 | 44,370 | 4,920 | 146,700 | 90 | 796.8 | 33 / 9 / 26 / 0 |
| `DEMO_GPS_Failures` | `dfad307b-1895-5941-9ba9-b5fd36edd222` | 2,745 | 30 | 37,333 | 44,280 | 118,890 | 0 | 672.4 | 29 / 5 / 23 / 0 |
| `DEMO_Speeding` | `55a868d5-35fd-5d36-ae45-bf7621cfb72b` | 6,430 | 30 | 89,982 | 102,840 | 0 | 30 | 1,781.3 | 22 / 21 / 0 / 0 |
| `DEMO_Speeding` | `746c2a3d-c5f2-5cfa-a4e1-e41c6cc72a57` | 6,383 | 30 | 90,013 | 101,430 | 0 | 0 | 1,781.5 | 19 / 18 / 0 / 0 |
| `DEMO_Mixed` | `82de2e77-9587-50c1-aab5-53030dc17f9f` | 6,069 | 60 | 165,375 | 196,620 | 292,140 | 420 | 3,459.3 | 62 / 33 / 27 / 0 |
| `DEMO_Mixed` | `9aa6e8af-f5bc-51a5-9edf-c4cb06a7edf3` | 7,406 | 60 | 198,453 | 244,440 | 245,880 | 180 | 3,670.9 | 58 / 37 / 20 / 0 |
| `DEMO_Mixed` | `9b297e0f-65b8-528d-80cd-0629f9f4d772` | 10,279 | 60 | 168,732 | 445,560 | 47,100 | 660 | 3,391.9 | 62 / 32 / 28 / 0 |

`M / S / G / O` means movement, stop, observation gap, and probable GPS outlier
event counts.

### Determinism

`DEMO_Mixed` was executed twice with the same revision, raw input, effective
configuration, and detector versions. Both runs produced semantic checksum
`eb076612075169dce91da8d4164bdb86a37e4c74e63b4f58137e880302ec8717`; event,
driver-statistics, dataset-statistics, and quality-report files were byte-for-
byte equal. Engine durations were 0.397820 s and 0.378028 s (absolute variation
0.019792 s). CLI wall time/peak RSS were 0.62 s/134,008 KB and
0.59 s/133,844 KB. Two samples do not establish normal timing variation or
performance improvement.

Persisted outputs for each dataset are in
[`data/scenarios/analysis_baselines/`](../../data/scenarios/analysis_baselines/).
They retain manifests, checksums, detected events, per-driver statistics, and
quality reports; raw temporary CSV exports were not retained.

## Verification

| Check | Result |
|---|---|
| Analyzer unit/CLI/contract suite | 28 passed |
| Pylance workspace diagnostics | 0 diagnostics |
| Draft 2020-12 schema self-validation | Configuration, event, and result-manifest schemas passed |
| JSON examples | Baseline config, event, and result-manifest examples validated |
| Event output validation | All four emitted event types validated against the event schema |
| Data quality on four live datasets | 0 invalid rows and 0 warnings per dataset |
| Demo revisions/counts before and after | All remained revision 1 with unchanged raw counts |
| Restricted DB role | Raw `SELECT` available; ground-truth and generation-run `SELECT` denied |
| Deterministic repeated execution | Semantic checksum and semantic output files matched |
| Core/Generator test suites | Not run; no Core/Generator code changed |
| Browser/UI checks | Not run; prohibited and not applicable |
| Session 06.2 | Not started |

No containers were restarted, no database writes/migrations were made, and no
commit or push was created.

## Baseline artifacts, tuning, and limitations

`docs/analysis-tuning-plan.md` describes configurable strategies, operational
measurements, the relative 30% improvement requirement, event Precision/Recall/
F1, retrieval Recall@K/Precision@K/MRR, answer accuracy/faithfulness, separate
development/tuning/held-out sets, event observability, and one-to-one temporal
matching. No 30% improvement is claimed or guaranteed. No ground-truth labels
were opened for these baseline measurements.

Known limitations: cadence estimation can be biased if missing observations
dominate; the stop anchor is fixed; a lone high-speed interval is not enough to
call a coordinate an outlier; accuracy has not been measured against labels;
the CLI currently reads each input file into memory; and no full database
adapter, persistence, geographic enrichment, map matching, road speed-limit
analysis, city events, trip segmentation, or semantic chunking exists.

**Readiness for Session 06.2:** the versioned raw-GPS events, evidence,
statistics, and baseline artifacts are available for a separately authorized
geographic enrichment and semantic-chunking design. No Session 06.2 behavior
has been implemented.
