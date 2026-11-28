# GPS Simulation Engine

## Scope

The Session 03 engine is a standalone Generator module. It consumes a
`RouteSnapshot` and a validated `GenerationConfig`, and produces raw GPS
observations, independent ground-truth events, statistics and validation
results. It has no HTTP, database or routing-provider dependency.

## Architecture

The module is under `components/generator/simulation/`:

- `configuration.py`: Pydantic/JSON Schema configuration validation.
- `clock.py`: timezone-aware one-second default internal clock.
- `vehicle_dynamics.py`: acceleration, deceleration and bounded movement.
- `rest_scheduler.py`: continuous, daily and weekly rest policy.
- `driving_profiles.py`: calm, moderate, aggressive, mixed and custom profiles.
- `anomalies.py`: independent GPS-failure and speeding streams.
- `gps_sampler.py`: interval sampling and deterministic GPS noise.
- `ground_truth.py`: independent event collection.
- `engine.py`: state-machine and route movement orchestration.
- `export.py`: separate raw, ground-truth, metadata and validation exports.
- `cli.py`: local reproducible execution.

## Movement

Cumulative route distance is the authoritative internal position. The engine
uses `lookup_route_position()` and never generates fallback geometry. Segment
speed is the existing snapshot simulation limit, constrained by an explicit
limit when present. Provider routing duration and routing speed are not
interpreted as simulation limits.

## Clock and state

The internal step is exactly one second, independent of GPS sampling. Larger
internal step values are rejected rather than approximating route boundaries.
States
are `DRIVING`, `SHORT_STOP`, `BREAK`, `DAILY_REST`, `WEEKLY_REST`,
and `FINISHED`. The 270-minute continuous threshold starts a 45-minute break.
The daily threshold is 540 minutes between qualifying daily or weekly rests,
or up to 600 minutes on at most two extended periods per ISO week. The period
is assigned to the ISO week containing its start (the initial simulation
start or the end of the preceding qualifying rest), even if it crosses
Monday 00:00. A qualifying daily or weekly rest resets this counter when the
rest ends; local midnight does not. A qualifying 660-minute daily rest must
finish within 24 elapsed hours of the daily-period start. The 3360-minute
weekly and 5400-minute adjacent two-week limits are allocated by local calendar
week and are not cleared by weekly rest. If a limit is reached, the scheduler
holds weekly rest through the next week boundary when needed. Reduced weekly
rest is rejected and remains unsupported.

The independent validator reconstructs driving periods from the ground-truth
DRIVING, DAILY_REST and WEEKLY_REST events. It splits driving intervals at
local Monday boundaries for weekly totals, checks the daily rest deadline, and
counts extended periods by their starting week.

## Session 05 rest deadlines and version

These are educational simulation constraints, not certified transport-law
compliance. Simulator version `1.1.0` changes daily-rest scheduling and
validation: a qualifying 660-minute daily rest must finish within 24 elapsed
hours of the daily-period start (initial simulation start or the end of the
preceding qualifying daily/weekly rest). The scheduler starts daily rest no
later than the 24-hour deadline minus the configured rest duration. The
independent validator checks the rest end against that deadline. A terminal
simulation horizon that ends before a later rest deadline does not invent an
unobserved rest or future activity. Reaching the deadline without a completed
qualifying rest is invalid.

For this educational model, a qualifying 2700-minute weekly rest must finish
within seven elapsed days of the weekly-period start (simulation start or the
end of the preceding weekly rest). The scheduler starts early enough to preserve
time for the full weekly rest and possible intervening daily rest, continuous
break, and short stop. Reaching the terminal horizon before the seven-day
deadline does not assert a future weekly rest. Weekly driving and two-week
limits continue to use local Monday boundaries independently.

New simulation results and generation-run metadata record simulator version
`1.1.0`, the route snapshot checksum, and effective per-driver configuration.
Historical generation metadata is not rewritten. Identical seeds do not imply
identical results across simulator versions.

Short traffic stops do not reset continuous driving counters.

## Randomness

Stable SHA-256-derived seeds create separate random streams for speed,
anomalies and GPS noise. A synthetic UUID is derived for each missing driver
identity. Sampling interval changes do not modify anomaly or movement streams.

## GPS and ground truth

Raw observations contain exactly `driver_id`, `recorded_at`, `latitude`, and
`longitude`. GPS noise is applied only to exported coordinates. A terminal
observation is emitted at route completion if its timestamp is not already a
regular sample timestamp. Active GPS failures suppress observations without
altering true movement.

Ground truth contains the independent generation events. It is written only
to `ground-truth/`; it must not be exposed through raw observation exports or
sent to Analyzer/RAG.

## Session 04 interface

```python
result = SimulationEngine(config, snapshot).simulate()
observation_iterator = result.iter_observations()
ground_truth_iterator = result.iter_ground_truth()
```

Large imports should consume `iter_observations()` incrementally rather than
building a full in-memory batch.
