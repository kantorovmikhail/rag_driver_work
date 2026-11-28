# Generation Model

## Scope

Session 00 defines the GPS simulation contract only. It does not implement routing or movement algorithms.

## Configuration

Generation configuration includes target test, historical start time, timezone, driver count, sampling interval, ordered waypoints, route selection, profile, driving/rest policy, speed limits, failure settings, speeding settings, positioning error, seed, finish condition, and optional per-driver overrides.

Individual overrides are merged over the test-generation defaults; each effective configuration must be persisted for reproducibility.

## Predefined route

Astana -> Karaganda -> Almaty -> Shymkent -> Kyzylorda -> Zhezkazgan -> Karaganda -> Pavlodar -> Astana -> Kostanay -> Petropavlovsk -> Astana -> Uralsk -> Atyrau -> Aktau -> Atyrau -> Uralsk -> Astana.

Routes use real road geometry. Straight-line interpolation is not an acceptable source for final observations.

## Routing provider abstraction

The provider interface resolves ordered waypoints into immutable route legs and exposes geometry plus available road attributes and provider metadata. Providers lacking truck profiles or reliable speed/road attributes must document that generated truck behavior and speed limits are simulations rather than provider-derived facts.

## Profiles

`CALM`, `MODERATE`, `AGGRESSIVE`, `MIXED`, and `CUSTOM` affect target speed, acceleration, deceleration, variability, and speeding frequency. Driving style is independent of the driving/rest compliance policy.

## Speed limits

- Motorway: 90 km/h
- Divided road: 80 km/h
- Other road: 70 km/h
- Urban road: 50 km/h

Road classes are provider-dependent and must be represented as configuration assumptions when unavailable.

## Calendar and rest assumptions

Timezone-aware local calendar boundaries are used. A calendar week begins Monday 00:00 in the simulation timezone unless a future approved contract defines otherwise.

The default simulation policy is:

- 270 continuous driving minutes, 45-minute minimum break.
- Split break: unsupported and must remain disabled.
- 540 standard/600 extended daily minutes.
- 3360 weekly minutes.
- 5400 minutes across two consecutive weeks.
- 660-minute regular rest.
- Split daily rest: unsupported and must remain disabled.
- 2700-minute regular weekly rest.
- 1440-minute reduced weekly rest, compensation tracking only if fully implemented.

The reduced rest option remains disabled by default. These are not legal transport compliance rules.

Daily driving means driving accumulated between qualifying regular daily or
weekly rests; local midnight alone does not reset this counter. A qualifying
daily rest resets it at the end of the rest, including when that rest completes
on the same local date as the previous driving period. A qualifying 660-minute
daily rest must finish within 24 elapsed hours of the preceding daily-period
start (the simulation start for the first period, then the end of the prior
qualifying daily/weekly rest). The scheduler allows the full rest duration
before that deadline; a terminal horizon before a later deadline does not
invent future activity. The standard daily limit is 540 minutes; a period may use up to 600
minutes only if fewer than two extended daily-driving periods have already
been used in the ISO calendar week in which that period starts. A period that
crosses Monday 00:00 remains assigned to its start week and is counted once;
its driving seconds are nevertheless allocated to each calendar week for
weekly and two-week totals.

Weekly driving totals use local ISO calendar weeks (Monday 00:00). The
consecutive two-week limit is checked for each adjacent pair of calendar
weeks. Weekly and two-week driving totals do not reset after weekly rest;
weekly rest is scheduled when a cap is reached and held through the next
calendar-week boundary if necessary. Driving intervals crossing a local week
boundary are split for weekly totals. These timezone-aware rules are
educational simulation assumptions, not certified legal compliance.

The educational weekly-rest scheduling deadline is completion within seven
elapsed days of the weekly-period start (initial simulation start or the
completion of the preceding qualifying weekly rest). The scheduler starts the
45-hour rest early enough to complete before that deadline. Weekly and
two-week driving limits still follow the simulation timezone's local Monday
boundaries.

## Anomalies

GPS failure frequency and speeding frequency are expressed as events per driving hour. Sampling interval changes must not change the expected event rate. GPS failures preserve internal movement while suppressing observations. Speeding episodes contain sustained consecutive observations rather than coordinate jumps. GPS noise may vary stationary coordinates.

## Session 03 simulation

The standalone `components/generator/simulation` package consumes immutable
route snapshots and validates generation configuration. It uses a
timezone-aware simulated clock, cumulative route distance, independent
random streams and separate raw/ground-truth exports. Raw observations use
only the existing `location_history` fields. Generator ground truth remains
outside Analyzer/RAG inputs.

Session 03.1 restricts the internal simulation step to one second. It derives
truck speed limits from effective configuration and explicit snapshot limits
may only constrain that configured policy. Split breaks, split daily rest and
reduced weekly rest are configuration validation errors rather than silently
ignored options.
