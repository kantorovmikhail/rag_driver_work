# Session 05 — GPS Tracks, persisted audit, and demo scenarios

## Summary

Completed the non-browser Session 05 work: corrected the daily-rest deadline
validator, retained least-privilege database access for Generator, added a
read-only persisted-data audit, generated and audited four demo datasets, and
refreshed their result manifests. Updated API/database documentation and
instructions, including the mandatory prohibition on browser-based verification.
Browser tools were not used. UI acceptance remains a manual user task, and
Session 06 has not started.

## Changes

- Corrected the validator's daily-rest deadline check when a qualifying weekly
  rest is in progress. The deadline is satisfied when the qualifying 11-hour
  daily-rest portion completes; the next driving period still starts only after
  the full weekly rest ends. Added a regression test for this boundary.
- Preserved the `generator_runtime` least-privilege boundary: Generator may read
  bounded GPS history for preview but does not receive access to Core data,
  ground truth, generation runs, or route snapshots. The role was checked against
  the running database after Core initialization.
- Added `components/core/app/dataset_audit.py`, a read-only PostgreSQL audit of
  schema shape, observations, ground-truth references and JSON Schema,
  generation-run revisions, and route snapshot checksums. The report separates
  raw-data and privileged ground-truth results and does not export GPS
  coordinates or driver names.
- Added an API-based demo generation/resume script and refreshed per-dataset
  manifests with effective configuration, result summaries, historical ranges,
  profiles, job IDs, revisions, and checksums.
- Updated Core/Generator OpenAPI contracts and related dataset, integration,
  database, and scenario documentation.
- Put the browser prohibition at the beginning of `AGENTS.md` and
  `.github/copilot-instructions.md`; removed conflicting browser-permission
  wording. UI acceptance is explicitly left to the user.

## Demo datasets

All four datasets were generated through the Core and Generator APIs, published
at revision 1, passed simulation validation, and passed the persisted-data audit.
No GPS rows were inserted directly.

| Dataset | Test ID | Drivers | GPS observations | Ground-truth events | Verified scenario signals |
|---|---|---:|---:|---:|---|
| `DEMO_Baseline` | `e2077e75-6a2d-44d9-b469-e4a24f956fad` | 1 | 182 | 7 | No GPS_FAILURE or SPEEDING |
| `DEMO_GPS_Failures` | `13b04aa9-3c9f-4310-b6c2-5f8e94bbee5a` | 2 | 4,418 | 164 | 50 GPS_FAILURE; no SPEEDING |
| `DEMO_Speeding` | `cdca4cb8-0dbe-4ce5-888b-a2c4ba4635d6` | 2 | 12,813 | 170 | 62 SPEEDING; no GPS_FAILURE |
| `DEMO_Mixed` | `3844e05d-79bd-4a8e-bacc-797fbf48af15` | 3 | 23,754 | 504 | 78 GPS_FAILURE, 70 SPEEDING; CALM/MODERATE/AGGRESSIVE |

Audit found no invalid coordinates, duplicate observation keys, orphan
observations/events, invalid event durations/references, missing required
columns, route checksum errors, or ground-truth schema errors. The successful
`DEMO_Mixed` attempt is recorded alongside the earlier failed attempt. That
failure occurred before publication and left no partial dataset.

`DEMO_Long_Duration` was not generated. Safe repeated-route traversal and an
independent persisted multiweek rest-policy replay are not implemented or
validated. The persisted audit explicitly reports `rest_policy_replay` as
`not_performed`; these demo audits are not evidence of exhaustive legal
compliance.

## Environment inventory and retention

The inventory at
[`test-environment-inventory.json`](../../data/scenarios/quality_reports/test-environment-inventory.json)
records 45 environments, dataset revision sum 19, and zero active jobs. The four
new demo environments are included. Historical failed/cancelled jobs and all
other environments were retained. No cleanup candidate was considered safe:
verified owner/retention evidence was unavailable, and an empty or failed
environment alone is not sufficient justification to delete it.

The initial `DEMO_Mixed` failure is intentionally retained in job history. Its
successful retry is the published revision 1. No existing environment was
deleted as part of this work.

## Verification

| Check | Result |
|---|---|
| Generator tests | 56 passed, 1 skipped |
| Core tests | 8 passed, 8 skipped |
| Live HTTP integration tests | 5 passed on retry after generation completed |
| OpenAPI | YAML valid; deployed Core/Generator paths and methods matched the normalized contracts |
| Database access | Running `generator_runtime` role checked; GPS preview access retained and protected tables denied |
| Persisted audit | All four demo datasets valid; see `session-05.json` |
| Demo script | Python compilation passed; `--refresh-manifests` completed successfully |
| Compose | Core, Generator, PostgreSQL, and routing all healthy at final check |
| Browser verification | Not performed, as required |

Core PostgreSQL integration tests were skipped because `TEST_DATABASE_URL` was
not configured. The live runtime role was checked separately, but that does not
replace the skipped test suite. During resource-intensive demo generation, some
concurrent HTML/static HTTP requests timed out; the HTTP integration suite passed
after generation quiesced. Sustained responsiveness under concurrent load was
not established.

The following deeper lifecycle checks were not run in this session: a sustained
load test, exhaustive rollback/publication fault injection, cancellation and
lease-fencing races, and independent multiweek rest-policy replay. Do not infer
their success from the passing API tests or persisted audit.

## Manual UI acceptance — user action required

Open the application yourself at `http://127.0.0.1:18080`. For each test ID in
the table above, open its test details and select **GPS Tracks**:

1. Confirm the selected dataset/revision, driver list, GPS point count, and
   displayed time range match the corresponding manifest.
2. Select each driver and multiple drivers; confirm the route and counts update
   consistently.
3. Check the default/full range and a custom date-time range, including the
   empty-result state for a range with no observations.
4. On `DEMO_GPS_Failures` and `DEMO_Mixed`, inspect route discontinuities where
   GPS gaps exceed five minutes and confirm the legend/track rendering remains
   understandable. Confirm the other datasets show their expected scenario
   signals without asserting that GPS gaps imply a driving-rule violation.
5. Check zoom/pan, resize at narrow and wide viewport widths, and use keyboard
   navigation/focus through the controls.
6. If desired, open a pre-existing revision-0 empty environment and verify the
   empty dataset state; do not start a generation job for that check.

Visual layout, browser rendering, responsive behavior, and accessibility have
not been claimed as verified by automated or browser-based checks.
