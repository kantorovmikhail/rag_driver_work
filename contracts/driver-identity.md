# Driver Identity Contract

## Authoritative identity

`users.id` is the authoritative driver identity and remains a UUID. Human
names are labels, not keys; two drivers may share the same name. The existing
`display_name` field remains available to older API clients. Synthetic records
also expose `first_name`, `last_name`, and `driver_code`.

The Core directory endpoint is scoped to one selected test environment:

```http
GET /api/v1/tests/{test_id}/drivers
```

It returns only `driver_id`, `first_name`, `last_name`, `display_name`, and
`driver_code`, together with the test ID and active dataset revision. It does
not return raw observations, simulator configuration, route snapshots, ground
truth, or evaluation information.

## Synthetic naming

Generator uses fictional Russian- and Kazakh-appropriate given-name and
family-name lists in `components/shared/driver_identity.py`. It derives a
deterministic candidate from the driver's UUID using the
`gps-track-rag.synthetic-driver-identity.v1` namespace and resolves collisions
within a generated batch in UUID order. Names are Unicode/Cyrillic, stored
without transliteration or invented aliases, and use no external personal-data
source or LLM. Identity generation does not consume any simulation random
stream and is never based on driving profile.

Core backfills only the recognized legacy `Synthetic Driver N` placeholder.
It preserves meaningful existing display names and does not invent given or
family names for records of unknown origin. A missing human name is represented
as nullable name fields, not fabricated data.

## Driver codes and lifecycle

Codes use `DR-` followed by a decimal integer padded to at least three digits:
`DR-001`, `DR-002`, ..., `DR-1000`. Codes are unique within one test schema and
may repeat in another isolated test environment.

Core allocates codes inside the fenced dataset-publication transaction. A
per-test-schema monotonic sequence and unique index prevent concurrent
duplicates and code reuse. Allocation rolls back with failed publication.
`APPEND` retains all existing identities and assigns unused codes to new
drivers. `REPLACE` preserves the code and names for any driver UUID that
survives the replacement; new UUIDs receive fresh codes. The sequence is not
reset when driver rows are replaced or deleted.

## Identity snapshots and checksums

Enrichment reads one permitted driver-directory snapshot for the selected test
and dataset revision. Canonical serialization is UTF-8 JSON with Unicode
preserved, sorted keys, compact separators, and records ordered by canonical
lowercase driver UUID. The checksum covers `driver_id`, `first_name`,
`last_name`, `display_name`, and `driver_code`; its algorithm is SHA-256.

Keep these values distinct:

- test environment and raw `dataset_revision`;
- canonical raw-observation checksum;
- driver identity snapshot checksum;
- analysis-configuration checksum;
- base analysis-result checksum;
- semantic-corpus checksum.

Identity checksums belong to enrichment metadata, corpus manifests, and each
semantic document's provenance. They do not alter the base analysis manifest
or event detector inputs.

## Semantic documents and invalidation

Semantic documents retain UUID driver IDs and source-event UUID references,
and expose typed first name, family name, display name, and code fields in
addition to human-readable content. Documents contain the current Cyrillic
display name and code when available. If no name exists, use the code; if
neither exists, the explicitly marked fallback is `Driver ID <UUID>`.

An identity-only change leaves raw observations and base detected events
unchanged. Semantic documents that carry an older identity snapshot checksum
are stale and must be regenerated from the retained base events and current
driver directory. This session records the checksums and staleness inputs; it
does not implement persistent invalidation, background regeneration, or
historical artifact mutation.

## Future entity resolver

The future RAG `DriverEntityResolver` must be scoped to the selected test
environment and return authoritative driver UUIDs. It must support exact driver
codes, exact full names, given names, family names, case-insensitive matching,
Unicode normalization, Russian inflected forms, documented transliteration
variants, multiple driver references, conversational references to the
selected driver, and explicit unknown/ambiguous results. It must never select
the first ambiguous match or treat semantic similarity as identity proof.
Resolved UUIDs should be usable as exact retrieval metadata filters.

## Ground-truth boundary and evaluation

The identity directory is nonprivileged. Analyzer and RAG may read identity
fields and raw GPS only; they may not read or modify ground truth, generation
configuration, route snapshots, or privileged evaluation data. Evaluation
alone receives ground truth under its separately authorized contract.

Future comparisons of name-based, exact-filter, or combined retrieval must
hold the raw dataset, identity snapshot, corpus (unless chunking is the
variable), evaluation questions, embedding model, and LLM configuration
constant. Candidate metrics include identity-resolution accuracy,
wrong-driver retrieval rate, Precision@K, Recall@K, MRR, and answer accuracy.
Session 06.2 makes no measured retrieval-improvement claim.
