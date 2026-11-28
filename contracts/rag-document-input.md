# RAG Semantic Document Input Contract

Session 06.2 exports deterministic JSONL documents. Session 07.1 consumes the
published database form of those documents for embedding ingestion only.
Retrieval, LLM integration, persistent invalidation services, and evaluation
remain out of scope.

## Document identity and provenance

Every document has a stable UUID `document_id`, a typed `document_type`, and
the authoritative `driver_id`. The driver UUID is repeated in typed metadata.
The actual fictional `driver_first_name`, `driver_last_name`,
`driver_display_name`, and per-environment `driver_code` are queryable fields;
identity is not present only in natural-language text. Names may be duplicated
and are never authoritative identity evidence.

Provenance records the selected test ID and revision, canonical raw-observation
checksum, canonical driver-identity snapshot checksum, analysis-configuration
checksum, base analysis-result checksum, source event UUIDs, and source
interval references. A source may be an interval overlay (such as possible
speeding) without a base event UUID; its source interval references remain
explicit. Geographic documents also identify the provider and enrichment
versions and the checksum of the independent OSM PBF reference. The corpus
manifest records the same distinct checksums and the semantic-corpus checksum.
Identity-only changes do not alter the base analysis checksum.

## Supported document types

- `MOVEMENT_SEGMENT`
- `STOP_EVENT`
- `OBSERVATION_GAP`
- `GPS_OUTLIER`
- `POSSIBLE_SPEEDING`
- `CITY_VISIT`
- `CITY_PROXIMITY`
- `TRIP_SUMMARY`
- `DAILY_SUMMARY`
- `DRIVER_PERIOD_SUMMARY`

Documents are emitted only when corresponding analysis, geographic, or
temporal results exist. Geographic details contain matched road references,
OSM way IDs, road names/classifications, independent OSM `maxspeed` tags,
match quality, and place evidence. Where a named settlement has an OSM
administrative polygon, a stop within that polygon is emitted as `CITY_VISIT`
with its relation reference. Settlement-node proximity is the explicit
fallback where no matched boundary is available and is emitted as
`CITY_PROXIMITY`. Proximity is not proof of boundary entry. Modeled Valhalla
speeds, explicit OSM limits, and educational policy references are separate
provenance classes; modeled speed is never treated as a legal limit. Unknown
attributes stay unknown.

Speeding is an overlay and does not add interval duration to daily or period
totals. It requires reliable map matching, explicit OSM speed limits, two
consecutive reliable intervals, and a 5 km/h tolerance. Its wording describes
only a possible speeding signal, not a verified legal violation.

A GPS stop is not proof of rest or intent. Boundary membership is inferred
from GPS coordinates and inherits their location uncertainty.

## Temporal hierarchy and chunking

The replaceable `ChunkingStrategy` contract currently uses
`hierarchical-baseline` version `1.0.0` remains the backward-compatible default.
It creates compact deterministic event-level documents and links each document
only to its immediate containing level: events to inferred trips, trips to
local-day summaries, and days to driver-period summaries where those results
exist. The additional `hierarchical-enriched` version `1.0.0` strategy keeps
the same hierarchy and common document infrastructure while adding concise,
human-readable speed, coordinate, road, settlement, and evidence-limit
information where the existing analyzer and geographic results authorize it.
Both strategies use deterministic templates, not an LLM. Every document includes
historical timestamps, estimated measurements, evidence limitations, algorithm
and strategy versions, identity checksum provenance, and an estimated token
count.

Trip segmentation uses observed GPS intervals and a configurable long-stop
threshold, defaulting to 120 minutes. Daily totals use `Asia/Almaty` by
default; interval durations are split at local midnight. Movement, observed
stop, gap, and unknown/unreliable time reconcile against the base timeline.
Geographic overlays do not double-count time.

## Input boundary

Analyzer consumes only the four raw GPS fields:
`driver_id`, `recorded_at`, `latitude`, and `longitude`. It obtains the scoped
driver directory through a separately supplied Core snapshot and independently
matches raw observations to the approved local Valhalla/OSM reference data.
It does not read test-specific Generator route snapshots, generated routes,
ground-truth events, simulator speed, hidden anomaly schedules, or privileged
simulation configuration.

## Published corpus handoff

The Analyzer service retains normalized events, trips, summaries, run
manifests, and immutable semantic corpora in Core-migrated per-test tables.
Corpus identity is derived from the source revision, raw observation checksum,
driver identity checksum, analysis configuration, and semantic output. Multiple
operational runs with identical semantic inputs can reference one corpus.

RAG lists and explicitly selects any current, successfully published corpus
for the test; ingestion does not run automatically and does not require the
active-selection pointer to match. It verifies source revision, corpus
checksum, identity snapshot, and document checksums before and during the
lease-fenced publication. Stale corpora are rejected; source replacement does
not delete historical Analyzer results. Core, not Analyzer or RAG, owns the
fenced result and index publication transactions. The Analyzer HTTP shape is specified
in [contracts/api/analyzer.openapi.yaml](./api/analyzer.openapi.yaml); result
table ownership is specified in
[contracts/database/test-schema.md](./database/test-schema.md).

See `contracts/schemas/semantic-document.schema.json`,
`contracts/schemas/semantic-corpus.schema.json`, and
`contracts/examples/semantic-document.json`.
