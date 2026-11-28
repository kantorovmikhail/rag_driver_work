# GPS Analysis Engine

The Analyzer package is a standalone, deterministic Python library and CLI. It
accepts only `driver_id`, `recorded_at`, `latitude`, and `longitude`. It has no
database, HTTP, Core, or Generator dependency and never reads simulation
configuration, route snapshots, ground truth, or evaluation labels.

## Install and run

From the repository root, using the repository Python environment:

```bash
./.venv/bin/python -m components.analyzer.cli analyze \
  --input observations.csv \
  --config components/analyzer/config/analysis-baseline.yaml \
  --output-dir analysis-results/run-001 \
  --test-environment-id 11111111-1111-4111-8111-111111111111 \
  --dataset-revision 1
```

Installable package metadata and dependencies are in `pyproject.toml`.
Standalone runs do not contact PostgreSQL or Generator. The input may be CSV,
JSONL, or NDJSON and must include only the four raw GPS fields. Records are
validated; unordered records are sorted per driver and reported, while invalid
and duplicate records are explicitly reported and excluded. An existing
non-empty output directory is protected unless `--force` is provided.

Outputs are `events.jsonl`, `driver-statistics.json`,
`dataset-statistics.json`, `analysis-manifest.json`, and
`data-quality-report.json`. `--include-intervals` adds `intervals.jsonl`.

To add names/codes to semantic documents without changing base detection,
provide a single JSON response saved from Core's revision-scoped driver
directory:

```bash
./.venv/bin/python -m components.analyzer.cli analyze \
  --input observations.csv \
  --config components/analyzer/config/analysis-baseline.yaml \
  --output-dir analysis-results/run-001 \
  --test-environment-id 11111111-1111-4111-8111-111111111111 \
  --dataset-revision 1 \
  --driver-directory driver-directory.json
```

Enrichment adds `semantic-documents.jsonl`, `enrichment-metadata.json`, and
`corpus-manifest.json`. Its identity snapshot, corpus, source observation,
configuration, and base analysis checksums remain distinct. The core detector
still consumes only the four raw GPS fields.

Exit codes:

- `0`: analysis and exports completed without invalid input records.
- `1`: analysis and exports completed, but one or more input records failed
  validation; inspect `data-quality-report.json`.
- `2`: CLI, configuration, or input-file parsing error.

Warnings (for example, suspicious but not confirmed interval speeds) do not by
themselves change the exit status.

## Engine stages

1. Validate records and UTC-normalize timestamps.
2. Group by driver, reject every row sharing a duplicate driver/timestamp key,
   sort by timestamp, and report reorderings.
3. Estimate each driver's cadence as the median of positive observed intervals.
4. Calculate WGS84 geodesic displacement, elapsed time, bearing and
   displacement-based average speed per consecutive pair.
5. Mark gaps when elapsed time is strictly greater than
   `max(minimum_gap_seconds, median_interval * multiplier)`.
6. Detect only isolated coordinate jumps that meet the speed and return-to-
   prior-position criteria. High speed alone is a warning, not a confirmed
   outlier.
7. Detect stops with a fixed anchor radius, configured minimum duration, and
   minimum observation count.
8. Detect contiguous movement runs on usable intervals; short or slow intervals
   remain UNKNOWN.
9. Reconcile every driver's observation horizon as movement + stop + gap +
   unknown/unreliable time.
10. Normalize events, calculate statistics, and hash canonical semantic output.

Gaps take precedence over outliers, then stop intervals, then movement; all
remaining intervals are UNKNOWN. No movement distance or speed is calculated
across gaps or probable outlier intervals. Outlier events are point diagnostics
with zero duration and do not add time to the timeline.

## Baseline semantics and limitations

- Distance uses PyProj's WGS84 geodesic and represents straight-line
  displacement between samples, not road distance.
- Speed is displacement divided by elapsed time, not instantaneous or certified
  vehicle speed.
- A gap establishes missing observations only; its cause remains unknown.
- A stop is a bounded group of observed positions, not proof of rest, work,
  loading, refueling, sleep, engine status, or legal compliance.
- Stop grouping uses a fixed spatial anchor, so a slowly drifting trace will
  leave the radius rather than accumulate a stop from short pairwise distances.
- The median cadence is robust to a few long intervals but may be biased when
  missing observations dominate. This limitation appears in sampling metadata.
- A probable outlier requires two adjacent intervals above the suspicious-speed
  threshold, a sufficiently large jump, and a return near the preceding
  coordinate. Original coordinates are never modified or corrected.
- Evidence quality is qualitative support from GPS observations, not a
  probability or statement about driver intent.

All parameters and defaults are validated in `AnalysisConfig`; units and valid
ranges are in `contracts/schemas/analysis-config.schema.json`. Results capture
the effective config, hashes, detector versions, optional dataset context,
execution timing, events and evidence. Execution times/duration are excluded
from the stable semantic checksum.

See [the engine design](../../docs/gps-analysis-engine.md), the
[tuning plan](../../docs/analysis-tuning-plan.md), and the
[input contract](../../contracts/analyzer-input.md).

## Integrated Analyzer service

The same engine is exposed through the Analyzer service without adding Core,
HTTP, or database dependencies to `engine/`. Core creates and leases each
Analyzer job, applies the per-test result-table migrations, and publishes the
complete result atomically only while the worker still owns a valid lease.
Analysis runs and their immutable corpora remain available across dataset
replacement; API responses report revision/identity freshness rather than
silently substituting old results.

The local Compose service listens on `http://127.0.0.1:18082` and publishes its
interactive API contract at `/docs`. Set `ANALYZER_DB_PASSWORD` in the local
`.env` before deployment; Core and Analyzer must use the same value. The
`analyzer_runtime` login inherits read-only source/result grants and cannot
read ground truth, generation metadata, route snapshots, or the Core schema.
Core alone has write access to Analyzer result tables. CPU-heavy work executes
in a separate worker process, while the Analyzer API remains responsive.

Create a run:

```bash
curl -fsS -X POST \
  "http://127.0.0.1:18082/api/v1/tests/${TEST_ID}/analysis-runs" \
  -H 'Content-Type: application/json' \
  -d '{"analysis_configuration":{},"geographic_enrichment":{"enabled":false,"required":false}}'
```

The response includes the run and Core job IDs. Poll the returned `status_url`;
the Core job endpoint provides stage/progress details. Published event,
trip, summary, and corpus-document APIs are paginated and filterable. The
`active-analysis` API reports freshness and only accepts a run/corpus whose
dataset revision and driver identity snapshot still match the source. A corpus
with identical semantic inputs can be reused by multiple operational runs.

The web dashboard is available at `/`; it supports test selection, run
configuration, progress/result inspection, cancellation, corpus inspection,
and active-corpus selection. UI verification in this repository uses rendered
HTML and static/API checks; final visual and accessibility acceptance remains
manual.
