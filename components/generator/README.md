# Generator

## Responsibility

Retrieve test environments through Core, choose a test, configure and run routing/simulation, create synthetic users and GPS observations, persist route snapshots and ground truth, export datasets, and report progress.

## Database access

Generator writes per-test source and ground-truth tables. It must not create or delete test environments and must not expose ground truth to Analyzer or RAG.

## Implemented in this session

Session 02 provides the reusable routing module and a local Valhalla routing service.

## Run routing

```bash
docker compose up -d routing
docker compose ps routing
curl -fsS http://127.0.0.1:8002/status

pip install -e components/generator
PYTHONPATH=components/generator ROUTING_ENDPOINT=http://127.0.0.1:8002 \
  python -m routing.cli routes
PYTHONPATH=components/generator ROUTING_ENDPOINT=http://127.0.0.1:8002 \
  python -m routing.cli ready
PYTHONPATH=components/generator ROUTING_ENDPOINT=http://127.0.0.1:8002 \
  ROUTE_CACHE_DIR=components/generator/data/route-cache \
  python -m routing.cli build --route short --export-dir docs/exports
```

Custom routes:

```bash
PYTHONPATH=components/generator ROUTING_ENDPOINT=http://127.0.0.1:8002 \
  python -m routing.cli build \
  --name astana-karaganda \
  --waypoint "Astana:51.169392,71.449074" \
  --waypoint "Karaganda:49.8047,73.1094" \
  --export-dir docs/exports
```

## Inspect and validate exports

```bash
PYTHONPATH=components/generator python -m routing.cli validate docs/exports/short.json
PYTHONPATH=components/generator python -m routing.cli inspect docs/exports/short.json 100000
```

The cache directory is configurable with `ROUTE_CACHE_DIR`. Snapshot files use atomic publication and validate their SHA-256 content checksum before reuse.

The simulation engine supports only a one-second internal simulation step.
GPS sampling intervals may be 10, 30 or 60 seconds independently. Split
breaks, split daily rest and reduced weekly rest are unsupported and rejected
by configuration validation.

Generator assigns fictional Cyrillic given/family names deterministically from
the driver's UUID using the local identity helper in
`components/shared/driver_identity.py`. This separate identity calculation
does not consume movement, GPS-noise, failure, or speeding random streams.
Core allocates stable per-test `DR-001`-style codes during publication;
`APPEND` retains old identities and `REPLACE` preserves identities for driver
UUIDs that survive the replacement.

## Run simulation

Session 03 provides a standalone, deterministic simulation engine. It consumes
a validated generation configuration and an existing immutable route snapshot;
it does not require Core, PostgreSQL or a routing provider.

```bash
PYTHONPATH=components/generator .venv/bin/python3 -m simulation.cli \
  --snapshot docs/exports/short.json \
  --config contracts/examples/baseline.json \
  --export-dir exports/session-03-short \
  --profile MODERATE
```

The CLI creates synthetic UUIDs derived from the seed and driver index. Raw
GPS observations are written under `raw/observations.csv`; independent ground
truth is written under `ground-truth/events.jsonl`.

Python interface:

```python
from routing.snapshots import load_snapshot
from simulation.configuration import load_generation_config
from simulation.engine import SimulationEngine

config = load_generation_config("contracts/examples/baseline.json")
snapshot = load_snapshot("docs/exports/short.json")
result = SimulationEngine(config, snapshot).simulate()

for observation in result.iter_observations():
    pass
for event in result.iter_ground_truth():
    pass
```

GPS observations use only `driver_id`, `recorded_at`, `latitude`, and
`longitude`. Generator ground truth is a separate artifact and must not be
passed to Analyzer or RAG.
Simulator version `1.1.0` schedules a qualifying 660-minute daily rest to
complete within 24 elapsed hours of the daily-period start. Its educational
weekly-rest completion deadline is seven elapsed days from the weekly-period
start. These simulation policies are not certified legal compliance, and
identical seeds do not guarantee identical outputs across simulator versions.

## Generator service

Start the complete project:

```bash
docker compose up -d --build
```

Open `http://127.0.0.1:18081`. The service provides liveness/readiness, route and
configuration APIs, asynchronous generation jobs, cancellation, result metadata,
and bounded raw-GPS observation queries.

## Active dataset tracks

Open Core → a test environment → **GPS Tracks** to inspect raw observations
from the active source dataset across generation runs. The driver selector
supports up to 20 selected drivers. Observation responses are ordered,
time-filterable, revision-checked, and bounded to 2,000 rendered points per
driver. The full source schema contract remains four columns; map downsampling
does not modify persisted observations.

The reusable persisted PostgreSQL dataset-quality audit and scenario-creation
CLI are not yet implemented. See the [validation status](../../docs/dataset-validation.md)
and [demo scenario status](../../docs/demo-scenarios.md).

## Tests

From the project root:

```bash
PYTHONPATH=components/generator ./.venv/bin/python -m pytest -q \
  components/generator/tests
```

Core PostgreSQL integration tests are in
`components/core/tests/test_integration.py` and require `TEST_DATABASE_URL`.
