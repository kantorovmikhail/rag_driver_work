# Session 08.2 — Semantic Chunk Improvement

## Executive summary

Session 08.2 adds the independently selectable
`hierarchical-enriched` 1.0.0 chunking strategy without changing the existing
`hierarchical-baseline` 1.0.0 text templates or historical identities.
The baseline remains the default. The enriched strategy uses only existing
analysis, temporal, identity, and geographic measurements.

No dataset, corpus, vector, or index was rewritten. No OpenAI request was
made. The existing revision 2 corpus and READY embedding index remain intact.

## Changed files

- `components/analyzer/engine/configuration.py`: nested chunking selection in
  `AnalysisConfig`.
- `components/analyzer/engine/semantic.py`: enriched strategy, strategy
  resolver, enriched event/geographic/summary content.
- `components/analyzer/engine/cli.py`: CLI honors the configured strategy.
- `components/analyzer/app/worker.py`: worker selects and applies the strategy.
- `components/analyzer/app/main.py`: strategy defaults and UI submission.
- `components/analyzer/app/templates/dashboard.html`: baseline/enriched
  configuration options and descriptions.
- `components/analyzer/engine/__init__.py`: enriched strategy exports.
- Analyzer tests and JSON schemas.
- `docs/semantic-chunking.md`, `contracts/rag-document-input.md`, and
  `docs/deployment.md`.

## Strategy implementation

Baseline behavior remains unchanged:

- strategy ID: `hierarchical-baseline`
- version: `1.0.0`
- existing compact templates and baseline document-identity seeds are preserved.

Enriched behavior:

- strategy ID: `hierarchical-enriched`
- version: `1.0.0`
- same hierarchy and immediate-parent linking.
- strategy-specific document identities and corpus checksum.
- baseline and enriched corpora are distinguishable through existing canonical
  checksum mechanisms.

The implementation includes both options in API defaults and the Analyzer
configuration page. The effective chunking configuration is recorded in
analysis/corpus metadata.

## Available analytical fields

The enriched templates use:

- driver code and display name;
- UTC ISO 8601 start/end timestamps;
- movement distance and time-weighted estimated movement speed;
- maximum reliable interval speed;
- movement start/end coordinates;
- stop-center coordinates;
- gap edge coordinates and gap displacement;
- outlier classification measurements;
- inferred trip and temporal summary aggregates;
- matched road names, OSM way IDs, and explicit OSM limits;
- settlement names, node coordinates/distances, and boundary evidence;
- possible-speeding evidence and source interval references;
- evidence quality and limitation text.

GPS displacement is not presented as road mileage. Stops are not presented as
confirmed rest. Possible-speeding text is explicitly non-legal. Absence of
speeding evidence is not interpreted as compliance.

## Representative movement comparison

Existing published real baseline chunk:

```text
Driver DR-003 — Тимур Абдрахманов travelled an estimated 152.2 km over 130 minutes on 2026-01-04 (from 2026-01-04T19:01:00+00:00 through 2026-01-04T21:11:00+00:00).
```

Isolated test-fixture enriched equivalent:

```text
Movement segment for driver DR-001 — Данияр Ахметов. Observed from 2026-01-05T00:00:00+00:00 through 2026-01-05T00:01:00+00:00 on 2026-01-05. Movement duration: 1 minutes. Estimated straight-line displacement: 0.22 km. Estimated time-weighted movement speed: 13.3 km/h (GPS displacement divided by elapsed interval time). Maximum reliable observed interval speed: 13.3 km/h. Start coordinates: 51.00000, 71.00000. End coordinates: 51.00000, 71.00200 (latitude, longitude). Matched road names: Abay Avenue. Matched OSM way identifiers: 123. Observed explicit OSM speed limits: 60.0 km/h (OSM way 123). Distance is GPS geodesic displacement, not road mileage.
```

Added information: metric semantics, maximum reliable interval speed,
coordinates, matched road, OSM way, explicit limit, and geographic limitation.

## Other document types

The following comparisons are verified fixture behavior or explicitly
unavailable:

- `STOP_EVENT`: enriched text adds the representative stop-center latitude and
  longitude and explicitly associated settlement evidence. It retains the
  stationary-like GPS and unverified-rest limitation.
- `OBSERVATION_GAP`: enriched text adds last/next coordinates and displacement
  where available. It states that the cause is unknown and movement is not
  inferred.
- `GPS_OUTLIER`: enriched text adds suspicious adjacent interval speed,
  minimum jump, and return distance when produced by existing detector
  attributes. It explicitly remains detector evidence, not real behavior.
- `POSSIBLE_SPEEDING`: enriched text adds observed GPS-derived speed, the
  applicable explicit limit and provenance, difference, duration, road names,
  OSM way IDs, match quality, interval count, and limitations.
- `CITY_VISIT`: enriched text names the settlement and distinguishes OSM
  administrative-boundary evidence from uncertainty.
- `CITY_PROXIMITY`: enriched text includes settlement name/type, node
  coordinates, distance, and match quality while preserving the proximity-only
  interpretation.
- `TRIP_SUMMARY`, `DAILY_SUMMARY`, `DRIVER_PERIOD_SUMMARY`: enriched text
  separates movement, stop, gap, unknown time, distance, and available counts.
  It adds possible-speeding event counts only for overlapping supported
  evidence and does not add event/interval totals again.

No real positive speeding or city-visit fixture was available in the existing
preserved FINAL_ENV corpus. Fixture coverage for possible speeding and both
place types is implemented and tested.

## Token accounting

Analyzer's existing estimate is UTF-8 bytes divided by four. It is not
equivalent to RAG's `cl100k_base` tokenizer.

Preserved revision 2 baseline corpus:

- documents: 72
- Analyzer-estimated tokens: 3,903
- actual local `cl100k_base` tokens: 5,352
- minimum: 54
- median: 73
- maximum: 101

The local tokenizer is available and a per-document smoke check confirmed
representative text remained far below the 8,191-document ingestion limit.
No enriched corpus was published, so enriched full-corpus token totals and
retrieval impact are not claimed.

## Suspicious 191 km GPS interval

Verified in the read-only revision 2 `location_history`:

- driver: `70db9e36-9b89-59ef-9c2d-834fb97550b7`
- previous observation: `2026-01-04T21:49:00+00:00`,
  `(49.81977195, 73.09678323)`
- interval start: `2026-01-04T21:50:00+00:00`,
  `(49.81183204, 73.10235387)`
- interval end: `2026-01-04T21:51:00+00:00`,
  `(51.16936925, 71.44905144)`
- elapsed time: 60 seconds
- geodesic distance: approximately 190.95 km
- derived displacement speed: approximately 11,457 km/h

The interval is consistent with a GPS coordinate discontinuity or generation
defect candidate, not a reliable plausible vehicle movement signal. No nearby
return pattern was found in the available observations. It is also not
classified as an observation gap. The existing outlier detector requires two
adjacent suspicious intervals plus return evidence, so this isolated
single-interval jump should not be silently reclassified under the existing
rules. It was excluded from geographic trace matching by the bounded provider
logic. No ground-truth or hidden-simulation parameter was accessed.

No detector threshold or Generator behavior was changed.

## Automated tests

- Focused semantic enrichment suite: 10 passed.
- Complete Analyzer suite: 65 passed, 1 warning.
- Complete RAG suite: 94 passed.
- Contract schemas validate the new analysis/chunking fields.
- The baseline document seed and baseline text remain covered unchanged.
- Enriched strategy identity, checksums, speed, coordinates, roads, limits,
  place evidence, and uncertain gap/outlier behavior are covered.

The VS Code test runner discovered no test items and was not used as a success
signal. All reported suite counts come from repository pytest commands.

## Docker and HTTP verification

The stable project identity remains `rag-track-rag`. Before rebuild no active
or cancelling mutating job was needed; the latest jobs are completed.

All six services remain healthy: Core, Generator, Analyzer, RAG, PostgreSQL,
and Valhalla routing.

Analyzer rebuild:

- affected service image: `rag-track-rag-analyzer`
- new container image ID:
  `sha256:32ac397cbce0140e4e353fb0d1b925bf56dce16ff1bab0b0671b2276b9c60d5b`
- live readiness: `LIVE`
- ready readiness: `READY`, database/core/geographic dependencies available.
- `/api/v1/analysis/defaults` returns both strategy choices.
- selected-test HTML displays both options and the baseline default.

No unrelated Compose project was modified.

## Preserved historical state

Revision 1 remains historical/stale. Revision 2 remains current.

- active corpus: `25febf16-5ff4-5d35-9a3a-c9e19b3752a2`
- baseline strategy: `hierarchical-baseline 1.0.0`
- corpus documents: 72
- READY embedding index:
  `9413aa69-411e-5813-a52b-c65f9815753e`

No new corpus or embedding ingestion was started.

## Remaining limitations

- Enriched retrieval-quality improvement was not measured.
- Enriched full-corpus local token totals are not available until a future
  owner-selected analysis is run.
- Positive real possible-speeding and city-visit examples are absent from the
  preserved revision 2 data.
- The suspicious interval has no unambiguous local implementation defect
  proven beyond it being an isolated coordinate discontinuity candidate.

## Manual acceptance

The owner should:

1. Open the Analyzer test page.
2. Select `hierarchical-enriched 1.0.0`.
3. Enable or retain geographic enrichment according to the next demonstration
   policy.
4. Start one new analysis explicitly.
5. Inspect baseline and enriched documents before activating a corpus.
6. Run embedding ingestion only if the owner accepts the cost and scope.
7. Perform visual and accessibility acceptance manually.
