# Session 04.2 — Generator Bugfix & Driver Configuration

## Summary

Investigated the preserved Northern Kazakhstan failure, corrected daily-driving
validation to follow qualifying-rest periods rather than local dates, added profile
assignment controls and weighted random profiles, and verified the final Docker
deployment with live API generation and PostgreSQL publication. Session 05 has not
started.

## Preserved failure investigation

Job `b16d1385-d301-4cd9-9c58-da104258c002` remains `FAILED` at 85%. Its target test
`b60ad05e-7585-4aee-b70a-cb68c8f1fa90` remains `EMPTY` at revision 0. The stored job
result identifies `GPS_SIMULATION`, five completed driver simulations, the fifth
driver as the current driver, and 4,055 accumulated observations. The stored error
remains the original generic `GENERATION_FAILED` message. No job-owned staging files
or published partial dataset were found.

The recovered configuration was five `MODERATE` drivers on route `northern`, seed
`20260105`, start `2026-01-04T19:00:00Z`, timezone `Asia/Almaty`, 60-second GPS
sampling, zero GPS-failure and speeding frequencies, and `END_OF_ROUTE`. The truck
configuration was 40 tonnes gross, 11.5-tonne axle load, 4.0 m high, 2.55 m wide,
and 18.75 m long. The policy was 270/45 minutes continuous driving/break, 540/600
minutes standard/extended daily driving, at most two extended periods per week,
3,360 minutes weekly, 5,400 minutes in two adjacent weeks, 660 minutes daily rest,
and 2,700 minutes weekly rest. Split breaks, split daily rest, and reduced weekly
rest were disabled.

The actual failure was the independent validator's interpretation of daily driving
as a sum over a local calendar date. It rejected calendar-date totals that can
legitimately contain more than one daily-driving period when qualifying daily rest
separates them. For example, the former replay's date-level totals included 39,354
seconds for one driver on Jan 5; that number alone does not establish a violation of
the 540/600-minute limit, which applies between qualifying rests. The scheduler's
reset at the end of qualifying daily/weekly rest was consistent with the agreed
policy. The earlier Session 04.2 change that retained the daily counter across
same-date rest was therefore incorrect and has been removed. The scheduler and
independent validator now use the same rest-period definition.

The failure occurred at the aggregate simulation-result validation gate, not at
route lookup, dataset staging, or publication. All five driver simulations had
returned data before the validator rejected the aggregate. The 85% progress value
was not evidence of a separate route-completion or publication stage. Core and
Generator logs had no simulator traceback, and progress history was not retained.

The failed job did not retain its route snapshot ID or checksum. Reproduction used
simulator version `1.0.0`, the recovered inputs, and the matching cached Northern
route snapshot `976e9528-c4eb-43b3-8038-271de7b17f06` (checksum
`e2b6abef0c75b2d684f726b46cda7948ee05abd963db6b3b174379c0f4a9a9d4`). Thus the
replay used the same route data available in the environment, but the historical
job record cannot prove the snapshot identity was byte-for-byte identical. The
corrected five-driver scenario completed and published successfully through the
final deployed application (see below).

## Daily-driving semantics

The simulation is an educational policy model, not certified transport-law
compliance. Its rules are:

- Continuous driving accumulates until a qualifying break of at least 45 minutes;
  short stops do not reset it. The limit is 270 minutes.
- A daily-driving period begins at simulation start or at the end of a qualifying
  daily/weekly rest. Driving accumulates until the next qualifying daily/weekly
  rest. Local midnight does not reset this counter; the counter resets when the
  qualifying rest ends. A new qualifying rest must begin within 24 elapsed hours
  of the period start and lasts at least 660 minutes.
- A daily period allows 540 minutes normally or up to 600 minutes if fewer than two
  extended periods have already been assigned to its start week. The period is
  assigned once to the local ISO calendar week (Monday 00:00) in which it starts.
  If it crosses Monday, it remains assigned to that start week.
- Driving seconds are split at local Monday boundaries for 3,360-minute weekly
  totals and the 5,400-minute rolling adjacent-two-week limit. Weekly driving
  totals are not cleared by weekly rest. Weekly rest is at least 2,700 minutes;
  the scheduler may hold it through the next calendar-week boundary when needed.
- Split breaks, split daily rest, and reduced weekly rest remain unsupported.

The independent validator reconstructs periods from driving and rest events,
checks daily-rest deadlines and extended-period quotas, and allocates weekly totals
by local calendar week. Targeted tests cover these boundaries; exhaustive legal
compliance is not claimed.

## Changes

- Corrected the simulator validator to measure daily driving between qualifying
  rests rather than summing all driving on a local date. Kept scheduler daily
  counters aligned with that rule and enforced the daily-rest deadline.
- Kept continuous-driving validation sensitive to short stops and qualifying
  breaks; split weekly driving at local Monday boundaries and count extended
  periods by their start week.
- Added boundary tests for midnight, same-date separated periods, daily over-limit,
  rest resets/deadline, ISO-week crossing and weekly totals, extended-period quota,
  and intentionally invalid event sequences.
- Added `UNIFORM`, `INDIVIDUAL`, and seeded `RANDOM` assignment. Random weights
  default to CALM 30%, MODERATE 50%, AGGRESSIVE 20% and must total 100%.
  Deterministic assignments are submitted as per-driver overrides; individual
  choices are retained when the driver count changes. Valid CUSTOM parameters are
  supported and persisted.
- Added seed guidance and a random-seed action. The assignment preview is derived
  deterministically from the seed and weighted probabilities.
- Preserved compact publication results with per-driver statistics and improved
  structured generation errors and error rendering.
- Updated the UI asset cache token to `20261126-044` so clients do not reuse the
  prior JavaScript/CSS URLs after the UI changes.

## Automated verification

The final source test runs completed before the asset-token-only change:

| Suite | Passed | Failed | Skipped | Deselected |
|---|---:|---:|---:|---:|
| Generator, including HTTP and Valhalla integrations | 52 | 0 | 0 | 0 |
| Core, including PostgreSQL-backed tests | 15 | 0 | 0 | 0 |

The four formerly deselected Generator integration tests were enabled with
`RUN_VALHALLA_INTEGRATION=1` and ran in the 52-test suite. Core emitted 14
deprecation warnings from existing Starlette/templating APIs; they did not fail
tests. JavaScript syntax and deterministic weighted preview checks passed. The
seed action and per-driver CUSTOM controls were verified in the shipped source and
HTTP-rendered dashboard. No browser automation was launched.

## Final Docker deployment

Before teardown, there were no pending/running/cancelling jobs and no unexpired test
locks. The original failed job and the user's existing dataset were checked. The
`.env` file remained present with SHA-256
`b4e1bb6c2105fa4f8dc6b40d69995510982ee7bd3e69f732cc0f16c6d6ae3720`; credential
values were not exposed. The existing named volumes were retained:

- `rag_track_rag_postgres_data`
- `rag_track_rag_route_cache`
- `rag_track_rag_generator_staging`
- `rag_track_rag_routing_map`
- `rag_track_rag_routing_tiles`

Compose was validated, then the `rag-track-rag` project was brought down without
removing volumes and rebuilt/recreated with `--force-recreate --remove-orphans`.
The final healthy containers use:

| Service | Image ID | Host port |
|---|---|---:|
| Core | `sha256:8886b2754ced64705c374645d7a1fd06bcde7f51442e9bca114d3536475e9ed3` | 18080 |
| Generator | `sha256:8721ccdb3bc3007f017f91ed20fe7151c48b41d041fb27106a4ef2c34cde6a4a` | 18081 |
| Routing | `sha256:4d3ef9f43e02307dec5dad9d32128c53d0ba03ba92935b541eabf53e37eeb6f9` | 8002 |

The Routing image/graph was not rebuilt. Final Core and Generator readiness checks
returned HTTP 200; Compose was left running.

## Live API generation and PostgreSQL publication

All verification used dedicated test environments; no existing user test was
overwritten.

### Northern Kazakhstan: five MODERATE drivers

- Final deployment test: `489985f6-c038-47d7-9f53-f72d2426ef2e`
- Job: `f5df6b06-1b15-4caf-8b82-40bb1cd4d4fd`
- Status: `COMPLETED`; all five drivers completed; independent validation returned
  `valid: true` with no issues.
- Configuration: route `northern`, seed `20260105`, historical start
  `2026-01-04T19:00:00Z`, `Asia/Almaty`, 60-second sampling, GPS failures and
  speeding disabled, `END_OF_ROUTE`, and the policy listed above.
- PostgreSQL: 5 drivers, 16,745 observations, 278 ground-truth events, one
  generation run. Test transitioned from `EMPTY` revision 0 to `READY` revision 1.
- The test lock was released and the Generator staging directory was empty.

### Weighted RANDOM

- Final-image test `5a343973-4c25-455d-8e44-ae0f84db030e`; job
  `ab1a6348-1da8-4ab0-98c5-f047c4961e35`; status `COMPLETED`, revision 1.
- The ten actual profiles matched the deterministic preview for seed `20260105`
  and weights 30/50/20:
  `CALM, MODERATE, MODERATE, MODERATE, AGGRESSIVE, MODERATE, MODERATE, CALM,
  MODERATE, MODERATE`.
- PostgreSQL: 10 drivers, 1,801 observations, 70 ground-truth events, one run.
  Persisted job configuration contains the same ten indexed profile overrides.

### INDIVIDUAL and CUSTOM

- Final-image test `059ba576-6a7f-4c13-b4a6-e81f0dfa67a2`; job
  `16c5c4ea-fc93-4594-a089-1d220d3b84d2`; status `COMPLETED`, revision 1.
- Actual and persisted profiles: CALM, CUSTOM, AGGRESSIVE. The CUSTOM driver's
  target speed 78 km/h, acceleration 0.45 m/s², deceleration 0.75 m/s², speed
  variability 2 km/h, and speeding frequency 0 were retained.
- PostgreSQL: 3 drivers, 553 observations, 21 ground-truth events, one run.

A configuration with probabilities 30/50/19 was rejected by the deployed API with
HTTP 422 and structured `VALIDATION_FAILED` details identifying the total-100%
rule. It did not create a generation job.

## HTTP UI verification

- Core and Generator dashboards returned HTTP 200; their OpenAPI documents and
  readiness endpoints returned HTTP 200. Core/Generator navigation links resolved
  to the configured public URLs.
- The rendered Generator dashboard contains the seed action, profile assignment
  selector, probability inputs, and driver-profile controls.
- The cache-busted JavaScript and CSS URLs (`?v=20261126-044`) returned HTTP 200.
  The served JavaScript SHA-256 matched the source file byte-for-byte.
- Completed job HTML rendered per-driver statistics for the published scenarios.
  The original failed-job HTML still renders its stored error code and message.
  Automated rendering tests cover the structured optional error fields.

## Data preservation and final state

The original job remains `FAILED` at 85% with its stored result/error unchanged;
its original test remains `EMPTY`, revision 0. The pre-existing user dataset
`ecbb3494-9507-4c8f-b8b5-1244d5338574` remains `READY`, revision 2, with 2 drivers,
348 observations, 14 ground-truth events, and 2 generation runs. No volumes were
deleted. At the final check there were zero active jobs, zero active locks, and
zero job-owned staging entries.

The recorded environment count was 27 before Session 04.2 work, 35 immediately
before the first clean deployment, and 41 after dedicated verification scenarios.
The user's existing dataset and revision remained unchanged.

## Limitations and manual acceptance

- These are educational simulation constraints, not certified legal compliance.
  The application also reports that daily/weekly rest compliance has not been
  exhaustively validated across every possible event combination.
- The original job did not retain its route-snapshot identity, so the exact
  historical snapshot cannot be independently proven from the job record.
- Browser automation was intentionally not used; the user should visually inspect
  the deployed interface at `http://127.0.0.1:18081/`. Verify the assignment
  selector, weighted preview, seed button, individual profile retention, and
  CUSTOM controls. Do not select the original failed test for generation; use a
  dedicated verification environment and avoid starting a new job unless desired.
- Docker Compose is intentionally left running. Session 05 has not started.
