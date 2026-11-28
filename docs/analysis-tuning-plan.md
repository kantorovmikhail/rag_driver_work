# Analysis Tuning Plan

## Baseline and controlled parameters

The current baseline is defined in
[`analysis-baseline.yaml`](../components/analyzer/config/analysis-baseline.yaml).
Sampling, gap, outlier, stop, and movement stages expose replaceable protocols.
Parameters include median sampling estimation; minimum gap and cadence
multiplier; stop radius/duration/observation count; movement minimum speed and
duration; and outlier suspicious speed, jump size, and return radius. All
effective values, schema versions, and algorithm versions are recorded with
each analysis.

Potential future comparisons include rolling-window cadence estimation,
adaptive stop geometry, a more robust trajectory-outlier model, and alternative
movement thresholds. Tune one controlled factor at a time where practical;
retain baseline artifacts and dataset revisions.

## Measurements

Record source revision and raw-observation checksum, driver/observation counts,
event counts, per-driver statistics, configuration hash, analyzer/detector
versions, semantic-result checksum, execution duration, and approximate peak
memory. Separate analysis time from input export and output writing. Repeat
representative runs to estimate natural timing variation. These are operational
measurements, not evaluation scores.

The assignment's **at least 30% relative improvement** means a measured metric
must improve by at least 30% relative to a measured baseline (for a higher-is-
better metric, `(new - baseline) / baseline >= 0.30`; for a lower-is-better
metric, `(baseline - new) / baseline >= 0.30`). It must exceed ordinary
measurement fluctuations in a controlled comparison. The direction, metric,
baseline, dataset split, and uncertainty should be reported. No metric is
promised to improve, and the baseline must not be artificially weakened.

## Future evaluation design

Analyzer must remain independent of hidden labels. Evaluation should measure
event detection against independently held-out ground truth with precision,
recall, and F1, using explicit observability rules and one-to-one temporal event
matching (one detected event cannot satisfy multiple expected events, nor can
one expected event validate multiple detections). Missing GPS data can make an
event unobservable; Evaluation must distinguish unobservable cases rather than
scoring them as ordinary misses.

Retrieval evaluation belongs to RAG/Evaluation and may include Recall@K,
Precision@K, and MRR. Answer evaluation may include answer accuracy and
faithfulness. Keep separate development, tuning, and held-out evaluation sets;
do not tune on held-out labels or expose expected answers to Analyzer. Pin
dataset revisions and algorithm/configuration versions for every comparison.

Session 07.1 records embedding provider/model, dimensions, effective
configuration, input policy/version, source corpus and identity checksums,
token counts, provider request/retry counts, duration, and cache reuse. It
does not perform retrieval or report retrieval-quality or answer-quality
metrics. Later comparisons must pin these inputs before measuring Recall@K,
Precision@K, MRR, latency, or cost.

For future RAG driver-identity experiments, additionally freeze the exact
driver identity snapshot checksum and semantic corpus checksum. Compare
name-based content retrieval, exact resolved-driver UUID/code filters, and
combined filtering against identical raw datasets and evaluation questions.
Identity-only changes invalidate semantic documents that contain the old name,
but do not invalidate or rerun base GPS event detection. Session 06.2 records
the separate identity/enrichment/corpus checksums; persistent invalidation and
regeneration remain future work.
