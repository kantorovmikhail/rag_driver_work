# Session 09: final acceptance and submission documentation

Scope: read-only acceptance and documentation; no application, corpus,
embedding, dataset, service or history changes. Created the English assignment
report and video script and updated the root README.

- FINAL_DEMO revision 1: 1,404 published enriched documents, 1,404-vector READY
  index and zero possible-speeding documents. All ten effective generation
  configurations had injected speeding frequency 0; exact interval speed/OSM
  limit pairs are not persisted, so the exact reason for no detected events
  cannot be determined. Geographic match coverage 32.09% of eligible
  intervals and explicit-limit coverage 64.19% of matched intervals.
- Focused mocked RAG tests: 66 passed, one Starlette/AnyIO deprecation warning.
  Prior full-suite counts are identified as historical in the assignment.
- Compose configuration and service/HTTP checks were performed without a
  restart or provider request. Visual/accessibility checks and video recording
  remain owner actions.
- This workspace has no Git repository metadata, so tracked/untracked/ignored
  status cannot be verified or committed here. Before publishing, the owner
  must restore or establish the repository, inspect all candidate files and
  exclusions, especially local `.env`, generated data and map caches, and
  review the submission. `data/scenarios/analysis_enriched` contains roughly
  117 MB of generated analysis/cache data; `.gitignore` covers SQLite files
  but not all generated JSON/JSONL files. No data was removed.
- Assumptions: current database state is the intended demonstration snapshot;
  example measurements are historical observations, not a benchmark.
  Unresolved: owner-recorded video link, manual UI/accessibility acceptance
  and repository/submission setup.
