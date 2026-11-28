# Demonstration Scenarios

## Session 08 educational RAG examples

On 27 November 2026 the published Analyzer documents, driver directory and
ready compatible indexes were inspected read-only. The sample documents were
already in English; driver display names were not translated. Current collections
can become stale after dataset changes, so verify their status before a demo.
Select the indicated dataset in the Assistant:

1. **DEMO_Mixed:** “What movement evidence is available for DR-001?”
   DR-001 is Анастасия Захаров.
2. **DEMO_Mixed:** “What observed stops are described for DR-003?”
   DR-003 is Кирилл Каримов; published stop documents exist.
3. **DEMO_GPS_Failures:** “What GPS signal gaps are described for DR-002?”
   DR-002 is Олжас Есенов; published gap documents exist.
4. **DEMO_GPS_Failures:** “What activity evidence is available for DR-001?”
   DR-001 is Алия Захаров; movement, stop and daily-summary documents exist.
5. **DEMO_Mixed:** “What does the daily activity summary say about DR-003 on January 5, 2026?”
   A daily summary for that driver and date exists. For an exact date constraint,
   set both date filters in Advanced settings; English date interpretation is
   not guaranteed by the existing query interpreter.
6. **DEMO_Mixed:** “Summarize the published movement evidence for DR-001 and cite the sources.”
7. **DEMO_Baseline:** “Do the published documents in this dataset include GPS signal-gap evidence?”
   For a deterministic no-matching-evidence demonstration, select **GPS signal
   gap** under document types in Advanced settings. The inspected collection
   contained no such documents; this does not prove that no gap occurred.

The questions are examples grounded in existing document availability, not
promises about ranking or answer quality. Top-K is not a complete enumeration.
No new paid provider request was made to validate these English questions.

## Status

Four scenarios were generated and audited through the Core and Generator APIs.
Each has a persisted configuration/result manifest under
[`data/scenarios/manifests/`](../data/scenarios/manifests) and a read-only
PostgreSQL audit in
[`data/scenarios/quality_reports/session-05.json`](../data/scenarios/quality_reports/session-05.json).
No GPS rows were inserted directly.

| Name | Test ID | Revision | Drivers | Observations | Ground-truth events | Verified scenario signals |
|---|---|---:|---:|---:|---:|---|
| `DEMO_Baseline` | `e2077e75-6a2d-44d9-b469-e4a24f956fad` | 1 | 1 | 182 | 7 | No GPS_FAILURE or SPEEDING events |
| `DEMO_GPS_Failures` | `13b04aa9-3c9f-4310-b6c2-5f8e94bbee5a` | 1 | 2 | 4,418 | 164 | 50 GPS_FAILURE; no SPEEDING |
| `DEMO_Speeding` | `cdca4cb8-0dbe-4ce5-888b-a2c4ba4635d6` | 1 | 2 | 12,813 | 170 | 62 SPEEDING; no GPS_FAILURE |
| `DEMO_Mixed` | `3844e05d-79bd-4a8e-bacc-797fbf48af15` | 1 | 3 | 23,754 | 504 | 78 GPS_FAILURE, 70 SPEEDING; CALM/MODERATE/AGGRESSIVE |

All four simulation-time validations and persisted raw/privileged audit sections
passed. The initial `DEMO_Mixed` attempt failed validation before publication
because the validator treated a 45-hour weekly rest as completing daily rest
only at hour 45. That failed job remains recorded, with no partial publication;
the daily-rest validator now recognizes completion of the 11-hour qualifying
daily-rest portion within the weekly rest. The successful retry published
revision 1 and the persisted audit passed.

## Session 06.1 raw-GPS analysis baseline

The complete revision-1 raw observations were exported read-only through the
restricted Analyzer role using only `driver_id`, `recorded_at`, `latitude`, and
`longitude`. Analysis did not read or compare against Ground Truth, privileged
reports, or Generator configuration. Results and per-driver statistics are
retained under
[`data/scenarios/analysis_baselines/`](../data/scenarios/analysis_baselines/).

| Dataset | Raw observations | MOVEMENT | STOP | OBSERVATION_GAP | GPS_OUTLIER |
|---|---:|---:|---:|---:|---:|
| `DEMO_Baseline` | 182 | 2 | 1 | 0 | 0 |
| `DEMO_GPS_Failures` | 4,418 | 62 | 14 | 49 | 0 |
| `DEMO_Speeding` | 12,813 | 41 | 39 | 0 | 0 |
| `DEMO_Mixed` | 23,754 | 182 | 102 | 75 | 0 |

These are operational detector counts, not correctness or event-detection
metrics. No Precision, Recall, F1, tuning, or claim of improvement was derived
from these datasets.

`DEMO_Long_Duration` was not generated. Repeated-route traversal for safely
producing a multiweek timeline and independent persisted multiweek rest-policy
replay are not implemented or validated. Do not treat other demo audits as
evidence of exhaustive rest-rule compliance.

## Intended scenarios

| Name | Route | Drivers | Interval | Intentional signals |
|---|---|---:|---:|---|
| `DEMO_Baseline` | Short Astana–Karaganda | 1 MODERATE | 60 s | None |
| `DEMO_GPS_Failures` | Northern Kazakhstan | 2 | 30 s | GPS failures |
| `DEMO_Speeding` | Northern Kazakhstan | 2 | 30 s | Speeding |
| `DEMO_Mixed` | Southern Kazakhstan | 3: CALM, MODERATE, AGGRESSIVE | 60 s | GPS failures and speeding |
| `DEMO_Long_Duration` | Repeated connected real route | 1 | Scenario-dependent | Multiweek rest periods |

Each created scenario records the effective configuration, simulator version,
route snapshot checksum, map dataset checksum, seed, assigned profiles,
revision, job ID, and validation result. The persisted audit reports counts and
integrity checks without disclosing raw coordinates or user names.

## Existing creation and inspection endpoints

Create test environments with `POST /api/v1/tests`, then submit generation jobs
to `POST /api/v1/generation/jobs`. The generated data is inspected from Core's
test details → GPS Tracks section or read via the bounded GPS API documented in
[`generator-integration.md`](generator-integration.md). Do not use the bounded
map response as a complete validation or export mechanism.

The API-based scenario CLI writes per-dataset JSON manifests; a separate JSON
Schema for those manifests is not defined. Create additional environments with:

```bash
./.venv/bin/python data/scenarios/generate_demos.py \
  --scenario DEMO_Baseline
```

The script refuses to reuse a name. Resuming a failed environment is allowed
only with `--resume-empty-test-id`, which requires the exact matching test ID,
an `EMPTY` status, revision 0, and no active job.
