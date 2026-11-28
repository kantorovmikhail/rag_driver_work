# Session 03 - GPS Simulation Engine

## Summary

Implemented a standalone deterministic GPS simulation engine under
`components/generator/simulation`. The engine consumes immutable
`RouteSnapshot` objects and validated generation configurations and emits raw
GPS observations, independent ground truth, statistics and validation results
without Core, PostgreSQL or a network routing provider.

## Architecture decisions

- Cumulative route distance is the authoritative true movement position.
- Existing `lookup_route_position()` and snapshot road segments are reused.
- The internal one-second clock is independent of GPS sampling.
- Random streams for motion variation, anomalies and GPS noise are derived
  separately from stable SHA-256 seeds.
- Synthetic driver UUIDs are deterministically derived from seed and index.
- Ground truth is kept in separate exports from raw observations.
- Reduced weekly rest remains disabled.
- A terminal observation is emitted at route completion if it is not already
  a regular sampling timestamp.

## Created and modified files

Created:

- `components/generator/simulation/__init__.py`
- `components/generator/simulation/models.py`
- `components/generator/simulation/configuration.py`
- `components/generator/simulation/engine.py`
- `components/generator/simulation/state.py`
- `components/generator/simulation/clock.py`
- `components/generator/simulation/driving_profiles.py`
- `components/generator/simulation/vehicle_dynamics.py`
- `components/generator/simulation/rest_scheduler.py`
- `components/generator/simulation/anomalies.py`
- `components/generator/simulation/gps_sampler.py`
- `components/generator/simulation/ground_truth.py`
- `components/generator/simulation/statistics.py`
- `components/generator/simulation/validation.py`
- `components/generator/simulation/export.py`
- `components/generator/simulation/cli.py`
- `components/generator/tests/simulation/test_unit.py`
- `docs/gps-simulation-engine.md`

Updated:

- `components/generator/pyproject.toml`
- `components/generator/README.md`
- `docs/generation-model.md`
- `components/generator/routing/snapshots.py`

## Implemented features

- Config loading and JSON Schema validation.
- Profile parameters and per-driver overrides.
- Vehicle acceleration/deceleration and route-end handling.
- Continuous, daily and weekly rest thresholds.
- Disabled reduced weekly rest.
- Deterministic short stops that do not reset continuous driving.
- GPS interval sampling and meter-based deterministic noise.
- GPS failure and speeding anomaly streams.
- Raw CSV, JSONL ground-truth, metadata and validation exports.
- Independent ground-truth events and true-motion statistics.
- Multi-driver orchestration and synthetic UUID generation.
- A `gps-simulation` executable CLI.
- Efficient snapshot lookup caching for route/road positions.

## Validation results

Focused unit tests:

- `components/generator/tests/simulation/test_unit.py`
- `5 passed`

Complete Generator test suite:

- `21 passed, 1 skipped`

The skipped test is the existing provider integration test that requires an
external routing service.

## Demonstration scenarios

### Short baseline

- Route: `docs/exports/short.json`
- Profile: moderate
- GPS sampling: 60 seconds in baseline test
- Complete route traversal: verified
- Maximum sampled true speed: 100 km/h in a 60-second/no-failure smoke run
- No long rest violation was detected in the unit smoke run.

### Northern route

- Route: `docs/exports/northern.json`
- One driver with GPS failures and speeding enabled
- Internal step: 60 seconds
- Execution: 0.127 seconds
- Observations: 3129
- Complete route traversal: verified
- Maximum true speed: 95 km/h

### Southern route

- Route: `docs/exports/southern.json`
- Aggressive profile
- Internal step: 60 seconds
- Execution: 5.586 seconds
- Observations: 61006
- Complete route traversal: verified
- Maximum true speed: 105 km/h

### Sampling independence

The short route was run with 10, 30 and 60 second GPS intervals. Elapsed true
simulation time remained 10360 seconds, maximum true speed remained
100 km/h, and ground-truth event count remained 7. Observation counts were
1036, 346 and 173 respectively.

## Performance

| Route | Distance | Internal step | Execution | Observations |
|---|---:|---:|---:|---:|
| Short | 215,327 m | 10 s | 0.014 s | 173 |
| Northern | 1,788,082 m | 60 s | 0.127 s | 3129 |
| Southern | 4,302,548.953 m | 60 s | 5.586 s | 61006 |

The longer southern run is not reported as a peak-memory measurement because
peak memory was not measured in the final smoke run. The engine reuses
snapshot cumulative geometry and cached leg/segment starts; it does not make
network requests.

## Reproducibility

The unit test verifies identical observations and ground-truth events for
identical snapshot/config/seed inputs. Sampling independence was verified
with 10/30/60-second observation intervals.

## Interface

```python
from simulation.engine import SimulationEngine

result = SimulationEngine(config, snapshot).simulate()
for observation in result.iter_observations():
    pass
for event in result.iter_ground_truth():
    pass
```

For large datasets, consume `iter_observations()` and `iter_ground_truth()`
instead of retaining all model objects. `export_simulation_directory()` writes
raw observations and ground truth to separate directory trees.

## Error handling

- Invalid route snapshots raise `ValueError`.
- Invalid configuration raises Pydantic validation or JSON Schema errors.
- Future historical start timestamps raise `ValueError`.
- Future generated end timestamps raise `ValueError`.
- Invalid snapshots or timestamps do not publish partial exports.

## Known limitations

- Extended daily day counting and two-consecutive-week compliance are tracked
  in the configuration model and validator only at a basic level; dedicated
  long-duration boundary tests remain unfinished.
- The initial rest implementation conservatively triggers full rests but does
  not implement split-break/split-daily-rest sequencing.
- City entry/exit events are labeled as inferred urban classification.
- Short-stop events are not separately emitted because the ground-truth
  contract has no `SHORT_STOP` event type.
- There is no persistent web UI or database publication in this session.
- Peak memory, repeated-lap routes and full 3-driver southern scenario were
  not exported during this session.

## Readiness for Session 04

The Session 03 package is implemented and ready for integration. Session 04
can consume `SimulationResult`, iterate observations and ground truth, or use
the export-directory interface. Core and database publication remain outside
scope.
