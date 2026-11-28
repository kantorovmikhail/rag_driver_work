# Deterministic Query Understanding (Session 07.2)

Query interpretation is deterministic, versioned, and independent of an LLM.
It is optional: `query_mode=advanced` enables natural-language date and
document-type inference and supported structured answer calculations. The
default `semantic` mode does not apply those inferred constraints or route
questions to calculations.
The response records `deterministic-query-understanding:1.0.0`,
`deterministic-driver-resolver:1.1.0`, and
`russian-temporal-resolver:1.0.0`.

## Driver identity

Identity is resolved only against the Core driver directory for the requested
test. UUID filters and codes are exact. Text names are Unicode NFKC
normalized, case-folded, and `ё` is normalized to `е`; exact full names,
first/last names, and a finite set of common Russian inflections are matched.
Name similarity is not used. Explicit driver UUID filters are validated against
that same directory and checked against detected natural references.

An ambiguous name returns candidate identities and a clarification outcome.
Both modes recognize known directory names and inflections, and exact UUIDs
and driver codes. An unknown explicit UUID or driver code requires
clarification. Unrecognized words, even after a driver noun, are not guessed
to be names; in the absence of another reference the scope is unrestricted.
Multiple natural identities are accepted only in explicit comparison wording;
structured multi-driver filters are supported directly.

An unknown or misspelled name can therefore broaden a query. Use the driver
filter or an explicit UUID/code when an exact scope is required; conflicts
between a recognized reference and the filter remain errors. A known name
that also happens to be an ordinary word can still be interpreted as a driver
reference.

Morphological handling is intentionally limited to deterministic suffix
forms for common Russian given-name and surname endings. It does not provide
complete Russian morphology, transliteration, alias discovery, or arbitrary
fuzzy matching. Names that do not match these rules may require an explicit
driver UUID/code. Duplicate names remain ambiguous.

## Temporal interpretation

The supported baseline timezone is `Asia/Almaty`; output bounds are converted
to UTC and represented as half-open intervals `[start_at, end_at)`.
Supported natural-language expressions include:

- `5 января 2026 года`
- `с 5 по 7 января 2026 года`
- `с 5 января по 7 января 2026 года`
- `сегодня`
- `вчера`
- `за последние N дней`, where `1 <= N <= 366`

Relative dates use an explicit request `reference_timestamp`, defaulting to
the actual current time, never to the newest historical observation. When an
absolute date omits a year, the year comes from that reference timestamp.
Structured and natural-language time intervals are intersected.

Temporal SQL uses interval overlap for documents with start/end times and
point membership for instantaneous records. A document ending exactly at the
requested start is excluded; a point at the start is included; a point at the
exclusive end is excluded. Unsupported or invalid detected date phrases
return a clarification/error instead of being silently ignored.

## Document types and intent

Conservative mappings cover observed stops, movement, GPS observation gaps,
possible speeding, city visits, and proximity. Proximity wording maps to
`CITY_PROXIMITY`; it is not treated as a `CITY_VISIT`. Structured type filters
are validated and intersected with natural mappings.

Count/total/duration/mileage wording is marked
`STRUCTURED_AGGREGATION`; exhaustive wording is marked
`EXHAUSTIVE_EVIDENCE`. These classifications do not select the execution path
in semantic mode. Advanced answer mode uses supported complete Analyzer
sources for structured calculations, or reports insufficient evidence.
Top-K alone cannot guarantee completeness.
