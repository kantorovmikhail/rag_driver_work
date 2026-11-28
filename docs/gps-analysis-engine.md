# GPS Analysis Engine

## Boundary and inputs

Session 06.1 adds an independent analysis engine. It consumes only raw
`driver_id`, `recorded_at`, `latitude`, and `longitude` values. Inputs are
validated, UTC-normalized, and grouped by driver. The source `location_history`
table and observations are never changed. The analytical library has no Core,
Generator, database, HTTP, geographic enrichment, or Evaluation dependency.

The future database/file adapter is responsible for a narrowly authorized,
consistent, complete source export and for recording the dataset revision. It
must not pass privileged simulation metadata or ground truth.

## Stages, detector interfaces, and precedence

`AnalysisEngine.analyze(observations, context)` validates and orders data,
estimates per-driver cadence, calculates WGS84 observation-pair measurements,
detects gaps and likely outliers, detects bounded stops and movement, assigns
remaining intervals UNKNOWN, calculates statistics, and produces versioned
events and checksums. `SamplingIntervalEstimator`, `GapDetector`,
`OutlierDetector`, `StopDetector`, and `MovementDetector` are replaceable
protocols; this session supplies one baseline implementation for each.

Primary classification is mutually exclusive: OBSERVATION_GAP first, then
unreliable intervals next to a probable GPS_OUTLIER, STOP, MOVEMENT, and finally
UNKNOWN. A GPS_OUTLIER is an additional zero-duration point diagnostic, not a
second time classification. Unknown/unreliable time is explicit in per-driver
statistics and optional interval diagnostics. Every driver's horizon reconciles
with movement, stop, gap, and unknown/unreliable durations.

## Baseline detectors

| Stage | Baseline | Configurable parameters |
|---|---|---|
| Sampling | Median of valid positive observation intervals | estimator method |
| Gap | Interval is a gap only when strictly greater than the maximum of the absolute and cadence-relative thresholds | minimum seconds, median multiplier |
| Outlier | Two adjacent high-speed intervals with a large excursion and return near the previous point | suspicious km/h, jump meters, return radius |
| Stop | Consecutive points remain within a fixed spatial radius from the first-point anchor | radius, minimum duration, minimum observations |
| Movement | Contiguous usable intervals at or above minimum displacement speed; run must meet minimum duration | minimum km/h, minimum duration |

## Unreliable displacement intervals

The existing isolated-return GPS outlier detector remains unchanged. It
requires two adjacent suspicious-speed intervals and a return near the prior
coordinate. Separately, an individual observation interval with displacement
speed at or above the existing 150 km/h outlier review threshold is classified
as `UNRELIABLE_DISPLACEMENT`. This is a conservative reliability guard, not a
legal speed limit or a claim that the endpoint observation is erroneous.

Unreliable intervals are excluded from reliable movement distance, movement
duration, average/maximum reliable speed, temporal movement totals, geographic
map matching, and possible-speeding detection. Their elapsed time remains
accounted as unknown or unreliable time. An unreliable interval does not create
a fictitious gap or movement connection. Valid movement before and after it
remains independently classified.

Defaults are maintained once in the validated `AnalysisConfig` model and are
also recorded in [the baseline config](../components/analyzer/config/analysis-baseline.yaml).
The JSON Schema is the formal range/unit contract.

## Event and evidence semantics

Initial event types are MOVEMENT, STOP, OBSERVATION_GAP, and GPS_OUTLIER. Event
IDs are deterministic UUIDv5 values derived from canonical event identity and
detector version. Evidence references retain boundary source record indexes,
timestamps, observation counts, the applied rule, and limitations rather than
duplicating raw coordinate histories.

Evidence quality levels are qualitative:

- HIGH: gap duration and both boundary samples are directly observed; a stop has
  at least two observations beyond its configured minimum and twice its minimum
  duration; or a movement segment has at least 20 sampled intervals.
- MEDIUM: configured detection criteria are met but those HIGH criteria are
  not. The return-pattern outlier detector always reports MEDIUM.
- LOW: evidence is limited or ambiguous; the baseline does not emit a detected
  event with LOW quality.
- UNKNOWN: no usable interval evidence exists (for example, insufficient
  observations for a cadence estimate).

Sampling-estimate reliability is HIGH at 20 or more intervals, MEDIUM at 5–19,
LOW at 1–4, and UNKNOWN with zero. Sampling variability is the interquartile
range (`p75 - p25`). A stop's reported first and last observations bound an
observed stationary-like interval; they are not exact physical onset/end
times. Both boundary-uncertainty flags are therefore true.

These levels describe evidence available in the GPS trace, not certainty about
real-world activities or causes. High estimated speed alone creates a review
warning; it is not treated as an invalid coordinate or proof of speeding.

## Determinism and versioning

Canonical JSON uses UTF-8, sorted object keys, compact separators, and no
non-finite JSON numbers. Configuration, sorted raw input, and semantic result
checksums use SHA-256. Stable event IDs do not use Python's process-dependent
`hash()`. Operational start/end timestamps and execution duration are included
in the manifest but omitted from semantic-result hashing. Analyzer,
configuration, event, estimator, and detector versions are explicit.

## CLI and exports

The CLI accepts CSV, JSONL, or NDJSON files with the four required source
fields. It writes JSON Lines for events and optional interval diagnostics, plus
driver statistics, dataset statistics, a version/checksum manifest, and a data
quality report. It protects non-empty output directories from accidental
replacement unless `--force` is supplied. Exit code 1 means outputs were
written but invalid input rows were reported; exit code 2 is a CLI/config/input
error. See [Analyzer README](../components/analyzer/README.md).

## Limitations and later handoffs

No observations are interpolated. No road distance, map matching, speed-limit
analysis, city classification, trip segmentation, semantic text chunking,
embeddings, retrieval, LLM processing, or Evaluation scoring is implemented.
These require separately authorized enrichment and/or later sessions. Possible
speeding and city visits remain Session 06.2 work.
