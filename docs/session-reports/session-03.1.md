# Session 03.1 - Simulation Correctness and Validation

## Summary

Session 03.1 reproduced and corrected simulation correctness defects.
The engine now uses a one-second internal step, effective-configured road
limits, explicit `SHORT_STOP` ground truth, disabled unsupported rest options,
and event-based compliance validation.

## Baseline 100 km/h root cause

The 100 km/h result was not reproducible with the enriched snapshot and final
effective configuration. A disabled-speeding moderate baseline on
`docs/exports/short-enriched.json` reached **88.195 km/h** at a one-second
step, below the 90 km/h motorway policy and consistent with moderate profile
target ratios and lower segment limits.

The Session 03 report value came from an earlier smoke run and large-step
implementation. The simulator now derives the truck limit from effective
generation configuration and constrains it with explicit snapshot limits.
Provider routing speed is never used as a simulation limit.

## Implemented corrections

- Restricted `SimulationEngine` to the documented one-second internal step.
- Derived road limits from effective motorway/divided/other/urban values.
- Treated explicit OSM limits only as lower constraints.
- Added `SHORT_STOP` to the Pydantic model and formal ground-truth schema.
- Emitted explicit simulated short-stop events without resetting continuous
  driving counters.
- Rejected split breaks, split daily rest and reduced weekly rest in Pydantic
  and JSON Schema validation.
- Updated example configurations to disable unsupported options.
- Added structured event-based validation fields.

## Supported rest policy

- 270-minute continuous-driving limit.
- 45-minute uninterrupted qualifying break.
- 540-minute standard / 600-minute extended daily limit.
- 660-minute uninterrupted daily rest.
- 3360-minute weekly limit.
- 5400-minute consecutive-two-week limit.
- 2700-minute uninterrupted weekly rest.

Unsupported and rejected:

- Split breaks.
- Split daily rest.
- Reduced weekly rest.

The validator checks emitted events rather than trusting only scheduler
counters.

## One-second verification

| Scenario | Distance | Drivers | Execution | Peak memory | Observations | Completed | Maximum true speed |
|---|---:|---:|---:|---:|---:|---|---:|
| Short enriched baseline | 215327 m | 1 | 0.816 s | 170787 bytes | 175 | Yes | 88.195 km/h |
| Northern anomalies | 1788082.488 m | 1 | 12.088 s | 2381056 bytes | 3123 | Yes | 95 km/h |
| Southern aggressive | 4302548.953 m | 1 | 36.586 s | 6066427 bytes | 7898 | Yes | 105 km/h |
| Southern three profiles | 4302548.953 m | 3 | 259.294 s | Not measured | 63685 / 32358 / 55461 | Yes | 105 km/h |

Memory values were measured with `tracemalloc`. The three-profile run used
259.294 seconds wall time without tracing overhead.

## Three-driver scenario

MIXED generated distinct profile assignments:

| Profile | Synthetic UUID | Completed | Observations | Ground-truth events | Maximum true speed |
|---|---|---|---:|---:|---:|
| CALM | `b3057859-ed91-5383-91fb-8612e64529cc` | Yes | 63685 | 982 | 105 km/h |
| MODERATE | `f963b0a9-ed91-5383-91fb-8612e64529cc` | Yes | 32358 | 1042 | 105 km/h |
| AGGRESSIVE | `b4f7b23f-45ae-5d58-89aa-f108e1f06c09` | Yes | 55461 | 892 | 105 km/h |

APPEND operations should include a run-specific seed or namespace to avoid
identifier collisions. Database publication remains outside this session.

## Sampling independence

The real short snapshot preserves elapsed time, route distance, maximum true
speed and complete ground-truth event tuples across 10/30/60-second GPS
intervals. The observations differ only by sampling cadence and noise.
An automated real-snapshot regression test is included.

## GPS failure terminal policy

GPS failures suppress observations and preserve true movement. The engine does
not backfill omitted positions. It emits a terminal observation only if route
completion is not already on a regular timestamp and the GPS failure is not
active at completion.

## Tests

- `28 passed`
- `1 skipped`

The skipped test is the existing provider integration test requiring a routing
service.

Regression coverage includes baseline speed, unsupported rest rejection,
one-second step restriction, `SHORT_STOP`, invalid continuous driving,
real-snapshot sampling independence and reproducibility.

## Diagnostic artifacts

Diagnostic plots/maps and export file-size measurements were not generated
in this session.

## Remaining limitations

- Long-duration three-calendar-week scheduler fixtures remain incomplete.
- Daily rest deadline and rolling weekly rest scheduling are not a complete
  certified compliance implementation.
- `iter_observations()` is incrementally iterable but still backed by
  materialized tuples.
- The southern and northern real-route results need persistent scenario exports
  before Session 04 integration.

## Session 04 interface

Use `SimulationEngine(config, snapshot).simulate()` or iterate
`iter_observations()` and `iter_ground_truth()`. Ground truth must remain
separate from raw observation exports and excluded from Analyzer/RAG inputs.
