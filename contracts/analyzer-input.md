# Analyzer Input Contract (Session 06.1)

## Dataset discovery and revision

Discover test environments through Core:

```http
GET /api/v1/tests?limit=100
GET /api/v1/tests/{test_id}
GET /api/v1/tests/{test_id}/statistics
```

`dataset_revision` from the test record/statistics identifies the active source
dataset. Analyzer must retain that revision with every derived result and must
discard or recompute derived output after the revision changes.

The analysis engine itself is a pure standalone library and does not connect to
PostgreSQL. A future adapter may connect with the restricted `analyzer`
PostgreSQL role. Core creates the authorized schema name as
`test_<test UUID without hyphens>`; never accept a schema identifier supplied
by a user or infer one from a test name. Resolve it from Core, validate the
UUID-derived name, and query only that schema. Keep database credentials in the
adapter/runtime; never pass them to the analysis engine.

## Permitted source

The Analyzer role may read only:

- `users(id, first_name, last_name, display_name, driver_code)` for
  nonprivileged identity enrichment.
- `location_history(driver_id, recorded_at, latitude, longitude)`.

The role must not read `generation_runs`, `ground_truth_events`, route snapshots,
Core job/lock state, or privileged validation reports. Geographic reference data
is not currently granted to Analyzer; request a separately reviewed contract
and role grant before depending on it.

The primary Analyzer input is exactly:

```sql
CREATE TABLE location_history (
    driver_id UUID NOT NULL REFERENCES users(id),
    recorded_at TIMESTAMP WITH TIME ZONE NOT NULL,
    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (driver_id, recorded_at)
);
```

Coordinates are WGS84 latitude/longitude in degrees. `recorded_at` is a
timezone-aware timestamp stored in UTC. The composite primary key makes each
driver's timestamp unique. Do not add derived speed, status, event, or heading
fields to this source table.

The engine requires timezone-aware timestamps and normalizes its parsed
observations to UTC for calculations; it does not mutate the source table or
input dictionaries. The IANA `timezone` in the analysis configuration is
validated against the runtime timezone database and is retained for local
calendar representation only.

## Query patterns

Use the Core-resolved schema and always constrain by selected driver and
revision. `location_history` is the active source table; publication replaces
its content atomically. Queries inside one PostgreSQL transaction observe a
consistent committed source state.

```sql
SELECT driver_id, recorded_at, latitude, longitude
FROM authorized_test_schema.location_history
WHERE driver_id = :driver_id
  AND recorded_at >= :start_at
  AND recorded_at < :end_at
ORDER BY recorded_at
LIMIT :page_size;
```

For large datasets, page by the ordered `(driver_id, recorded_at)` key rather
than loading every observation into memory. Read the Core revision before work.
Analysis output records that source revision and raw-observation checksum. A
future publisher must verify the revision again before publishing derived
results; a changed revision invalidates in-flight work and its cache keys.

Generator's Core GPS visualization API is bounded to 20 selected drivers and
2,000 rendered points per driver. It is intended for interactive display, not
for Analyzer's complete data ingestion.

## Observation limitations

- Sampling intervals may vary by scenario and driver.
- Position noise can create apparent movement, including while stationary.
- Missing observations are not proof of GPS hardware failure.
- A stationary GPS trace does not prove that the driver was resting.
- Observation-derived speed is an estimate between sampled positions.
- Legal speeding cannot be established without reliable applicable speed-limit
  information.
- Sparse observations may hide short stops, breaks, or other events.

Session 06.1 accepts only raw `location_history` fields and an optional test ID
and dataset revision as execution context. It calculates deterministic events
and statistics in process; driver identity is never passed into a detector.
Session 06.2 enrichment separately consumes one Core driver-directory snapshot
from `GET /api/v1/tests/{test_id}/drivers`. That response is scoped to the
selected test and dataset revision and contains only driver UUID, given name,
family name, display name, and stable code. The adapter must read the directory
and raw observations from a consistent database snapshot, or verify the
revision on both reads before enrichment.

Identity enrichment uses a canonical UUID-sorted directory snapshot and
records its SHA-256 checksum separately from the dataset revision, raw
observation checksum, analysis configuration checksum, base analysis-result
checksum, and semantic-corpus checksum. Identity fields enrich semantic
documents only; changing a name must not trigger base event detection.
Semantic documents carrying an older identity snapshot are stale and should be
regenerated from the existing analyzed events and current directory snapshot.
No persistent invalidation service is part of Session 06.2.

The engine infers events only from raw observations and the versioned analysis
configuration. It must not consume privileged configuration to recover
expected anomaly times or hidden Evaluation answers. Event, configuration, and
manifest contracts are in `contracts/schemas/`; the standalone CLI and output
artifacts are documented in `components/analyzer/README.md`.
