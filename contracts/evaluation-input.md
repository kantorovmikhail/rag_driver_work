# Evaluation Input Contract

Evaluation is a separate privileged component. It may read ground truth for
comparison, while Analyzer and RAG remain unable to read ground-truth contents.

## Dataset and identity matching

Discover the test and its active `dataset_revision` through the Core test and
statistics APIs. Match every expected event and every Analyzer result to the
same test UUID and dataset revision; do not compare output generated from a
different revision.

The Evaluation PostgreSQL role may read:

- `ground_truth_events` for the expected event set.
- `generation_runs` for generation-run UUID, revision, mode, status, and
  scenario linkage.
- `users` for nonprivileged synthetic driver display-name mapping.

It must not modify Core job/lock state or source observations. The database
grants are per-test-schema and are independent of test names.

## Expected events

The formal event contract is
[`ground-truth-event.schema.json`](schemas/ground-truth-event.schema.json).
Records carry a UUID, `generation_run_id`, `dataset_revision`, `driver_id`,
`event_type`, timezone-aware start/end timestamps, and event attributes.
Intervals are half-open for comparison: `[started_at, ended_at)`. A null end
represents an instantaneous or open-ended event only where the event contract
allows it.

Expected event categories include trip boundaries, driving, breaks, daily and
weekly rests, short stops, speeding, GPS failures, and city transitions. The
scenario manifest supplies the intended scenario purpose, seed, route snapshot
checksum, effective configuration, simulator version, and known limitations.

## Separation and limitations

Ground truth, true simulated speed, hidden anomaly timing, and privileged
validation output are Evaluation-only. Do not copy them into Analyzer tables,
RAG indexes, prompts, retrieval contexts, or user-facing analysis inputs.
Evaluation scoring algorithms are outside this contract and are not implemented
here.

Evaluation must account for source-observation limitations: GPS noise, sampling
cadence, suppressed observations, and gaps can make the expected event only
partially observable. A missing interval is not automatically a detected GPS
failure, and apparent GPS speed is not ground truth speed.
