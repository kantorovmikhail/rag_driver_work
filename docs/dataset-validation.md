# Dataset Validation

## Current validation layers

Generator validates each newly simulated result before staging and Core checks
publication ownership, schema, and transactional revision behavior. The
simulation validator checks observation coordinate/order invariants, ground
truth event durations, driving/rest constraints, speeding-event attributes,
and GPS-failure suppression. Formal configuration and event schemas are under
`contracts/schemas/`.

Run the currently implemented automated validation:

```bash
PYTHONPATH=components/generator ./.venv/bin/python -m pytest -q \
  components/generator/tests/simulation/test_unit.py
PYTHONPATH=components/generator ./.venv/bin/python -m pytest -q \
  components/generator/tests
```

Core and Generator publish into per-test schemas. GPS Tracks reports raw
observation counts and time coverage for the active revision; its rendering
endpoint is bounded and is not a full-dataset audit tool.

## Persisted audit

Core provides a read-only audit command for selected persisted test
environments. It checks required table columns, coordinate bounds, orphan and
duplicate observations, persisted ground-truth JSON Schema validity, event/run
and driver references, event time ordering, revision references, and route
snapshot checksums. Cadence gaps are not treated as errors because GPS failures
intentionally suppress observations.

Run it inside the Core container with one or more test IDs:

```bash
docker exec rag-track-rag-core python -m app.dataset_audit \
  --test-id TEST_UUID [--test-id ANOTHER_TEST_UUID]
```

The JSON output has separate `raw_data_report` and
`privileged_ground_truth_report` sections. The command starts a PostgreSQL
read-only transaction and never returns raw coordinates or user names. Keep
privileged output outside Analyzer/RAG input locations.

This audit does not independently replay daily/weekly rest policy over a
persisted multiweek timeline. Simulation-time validation and the persisted
structural audit are not certified legal-compliance verification.
