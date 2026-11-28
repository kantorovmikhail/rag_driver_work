# Session 06.3 — Analyzer Integration, Persistence and Web UI

## Outcome

Integrated the existing standalone Analyzer engine as a Core-managed service.
Analysis runs execute in a separate worker process, read only authorized raw
GPS/source identity fields, and publish through Core's lease-fenced atomic
transaction. Core owns the idempotent per-test result migration (`004`),
result-table write access, run history, and active-corpus selection.

Added persisted event, trip, summary, corpus, and semantic-document APIs;
freshness-aware active selection; cancellation and progress through Core jobs;
Analyzer dashboard/run/document pages; and navigation from Core and Generator.
Semantic documents now carry title, language, and source trip/summary references.
RAG receives read-only access only to published corpora, documents, and active
selection. Ground truth and Core jobs remain inaccessible to its database role.

The local `.env` has a generated Analyzer database password with restrictive
file permissions. Compose now requires an explicit configured value instead of
silently using a weak default.

## Verification

- Analyzer tests: **61 passed**.
- Core tests: **9 passed, 8 skipped** because `TEST_DATABASE_URL` is unset.
- Generator tests: **58 passed, 1 skipped**.
- Python compile, Docker Compose configuration, and both Analyzer/Core OpenAPI
  contracts validated.
- Recreated only the `rag-track-rag` Compose project. PostgreSQL, routing,
  staging, and cache volumes were preserved; all five services are healthy.
- Live PostgreSQL checks confirmed `analyzer_runtime` has source/result reads
  only, cannot read all of `users`, ground truth, Core jobs, or write result
  tables. RAG can read published semantic corpora/documents and active
  selection, but not analysis runs or ground truth.
- Analyzer API runs completed for the four demo datasets at revision 1:

  | Dataset | Raw observations | Events | Trips | Documents |
  |---|---:|---:|---:|---:|
  | `DEMO_Mixed` | 23,754 | 359 | 104 | 491 |
  | `DEMO_Speeding` | 12,813 | 80 | 7 | 95 |
  | `DEMO_GPS_Failures` | 4,418 | 125 | 51 | 184 |
  | `DEMO_Baseline` | 182 | 3 | 1 | 6 |

- A repeat `DEMO_Baseline` run reused the identical semantic corpus. Published
  corpora and active selections reported current revision/identity checksums.
  Core rejected activation of an unpublished run with HTTP 409 and preserved
  the prior active selection.
- Analyzer dashboard, test dashboard, run page, document detail page, CSS, and
  service readiness endpoints returned successful HTTP responses.

Two integration issues were found and fixed before completion: temporal
dataclasses could carry UUIDs into JSON publication, and Jinja treated
pagination dictionary keys named `items` as methods. Regression tests cover
both serialization and completed-run template rendering. The first
`DEMO_Mixed` attempt is retained as a failed historical run from before the
UUID fix; the subsequent run completed and published successfully.

## Limitations

Geographic enrichment was enabled for `DEMO_Speeding` and `DEMO_Baseline`.
Optional provider warnings were retained in run results and did not block
publication. No dataset was mutated solely to exercise the stale-after-revision
activation path; Core rejects stale revisions/checksums in the activation
transaction, while a live unpublished-run rejection was verified.

Visual layout and browser accessibility acceptance remain manual. No browser
automation or screenshots were used.
