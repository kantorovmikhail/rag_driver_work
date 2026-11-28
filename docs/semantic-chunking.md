# Semantic Chunking and Driver Enrichment

The Session 06.1 engine remains a pure raw-GPS detector. Session 06.2 adds a
separate enrichment step that accepts an `AnalysisResult` and one
revision-scoped Core driver directory snapshot. It never passes names, codes,
places, or generation metadata into trajectory detection.

## Identity enrichment

Core exposes only the selected environment's nonprivileged driver identity
directory. Enrichment validates the directory's test ID and revision against
the analyzed result, sorts identities by canonical UUID, and calculates a
SHA-256 over canonical UTF-8 JSON with Unicode preserved, sorted keys, and
compact separators. Duplicate names are allowed; duplicate IDs or codes in one
directory are rejected.

Documents carry typed UUID/name/code fields plus the same test ID, dataset
revision, raw-observation checksum, identity snapshot checksum, analysis
configuration checksum, and source analysis-result checksum. Content uses the
actual display name and driver code in Cyrillic where available. If the
directory has no usable name, it uses the stable code; if neither exists, it
records `identity_fallback_used` and explicitly labels the UUID fallback.

The current builder renders analyzed movement, stop, observation-gap, and
probable GPS-coordinate-outlier events. It does not claim that a GPS outlier is
speeding. Place references, possible-speeding events, inferred trips, and
daily/driver-period summaries have typed document categories but are not
generated until their authorized source contracts and event producers exist.
Geographic reference data remains ungranted to Analyzer.

## Checksums and staleness

The output includes `enrichment-metadata.json`, `semantic-documents.jsonl`,
and `corpus-manifest.json`. They separately identify:

1. raw dataset revision;
2. canonical raw-observation SHA-256;
3. driver identity snapshot SHA-256;
4. analysis configuration SHA-256;
5. base semantic-result SHA-256;
6. semantic-corpus SHA-256.

Changing a driver's label changes the identity snapshot and enriched corpus,
but not the base analysis result. Documents with an older identity snapshot
must be considered stale and regenerated from existing base events. Session
06.2 records enough provenance to detect that condition; it does not implement
a persistent invalidation service or rewrite historical artifacts.

## Semantic chunking strategies

`hierarchical-baseline` version `1.0.0` remains the default and keeps its
existing compact document text and document identities unchanged.
`hierarchical-enriched` version `1.0.0` is an additive strategy selectable
through `analysis_configuration.chunking`.

Both strategies preserve the event, trip, day, and driver-period hierarchy.
The enriched strategy adds existing time-weighted speed and maximum reliable
interval speed, coordinates, matched road/settlement evidence, and concise
limitations. It does not invent missing values or promote approximate GPS
displacement to road mileage or verified vehicle behavior.

The strategy identity and version remain in the effective analysis
configuration, document metadata, and corpus manifest. Strategy-specific
document identities and canonical corpus checksums make baseline and enriched
corpora distinguishable. Existing documents and indexes are not rewritten
when the enriched option becomes available.

## Future retrieval experiments

The future resolver must return exact driver UUIDs within the selected test
environment and report ambiguous/unknown names rather than choosing an
arbitrary match. Retrieval can then compare name text search, exact UUID/code
filters, and combined filtering. Experiments must pin the raw dataset,
identity snapshot, corpus (unless chunking is the independent variable),
evaluation questions, embedding model, and LLM configuration. No measured
optimization result is claimed here.
