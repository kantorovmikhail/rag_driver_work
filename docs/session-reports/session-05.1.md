# Session 05.1 — GPS Tracks Bugfix

## Root cause and correction

`formatTimestamp()` combined `dateStyle`/`timeStyle` with `timeZoneName` in one
`Intl.DateTimeFormat` options object. That combination is invalid and throws
before `loadDrivers()` updates the dataset range or appends driver `<option>`
elements, explaining the empty selector and stuck loading text. Node.js reproduced
the formatter exception without a browser.

Changed files:

- `components/core/app/static/gps-tracks.js`
- `components/core/app/templates/test-details.html`
- `components/core/tests/test_gps_tracks.py`

The formatter now uses explicit date/time components with `timeZoneName`.
Successful initialization selects only the first driver and automatically
loads its track. Select all and Clear remain available, with distinct colors
per driver. Failed driver/time-range requests now replace the loading text with
a reload instruction; failed track requests offer Show tracks as a retry.
Updated the GPS script cache version to `20261126-052`. Existing map controls,
time filters, gap segmentation, and empty-state handling were left intact.

## Verification

- Regression test: `pytest -q components/core/tests/test_gps_tracks.py` — **1
  passed**. It executes the actual formatter function in Node.js; no browser or
  browser automation was used.
- `node --check components/core/app/static/gps-tracks.js` — passed.
- Live DEMO_Mixed API: revision 1; 3 drivers; 23,754 GPS observations; 504
  ground-truth events. Driver observation counts are 7,406, 10,279, and 6,069.
- The drivers endpoint returned the historical range
  `2026-01-05T00:01:00+00:00` – `2026-01-12T23:23:33+00:00`.
- Each single-driver request returned its driver's data. A three-driver request
  returned 23,754 actual observations across the correct three driver IDs and
  3,000 displayed points (1,000 per driver). A one-instant time filter returned
  one matching point; an empty driver request was rejected with HTTP 422.
- After deployment, `/static/gps-tracks.js?v=20261126-052` returned HTTP 200
  and its bytes matched the corrected source. The details page references that
  cache version; the CSS asset also returned HTTP 200.

## Docker and data preservation

Before stopping the project, Core/Generator/PostgreSQL/routing logs were
collected, all `PENDING`, `RUNNING`, and `CANCELLING` job counts were zero, and
container labels confirmed the `rag-track-rag` project. Compose configuration
validated. The project was recreated with `docker compose down
--remove-orphans` and `docker compose up -d --build --force-recreate
--remove-orphans`; no volumes were removed. The existing Valhalla image was
reused and map/tile volumes were preserved.

Final Compose status: Core, Generator, PostgreSQL, and routing healthy. Public
ports remain Core 18080, Generator 18081, and routing 8002. The five existing
project volumes remain present. DEMO_Mixed still reports revision 1, 3 drivers,
23,754 observations, and 504 ground-truth events. No demo was regenerated.

## Limitations and manual acceptance

HTTP payloads, JavaScript syntax, and the affected formatter were tested; this
does not prove browser rendering or visual map behavior. A full DOM/browser
initialization was not executed, and the empty-dataset UI path was source
inspected rather than exercised against an empty environment. Perform manual
acceptance at:

`http://127.0.0.1:18080/tests/3844e05d-79bd-4a8e-bacc-797fbf48af15`

Confirm all three drivers appear, the range loads, the first driver's track
appears automatically, and selection, Select all, Clear, filters, map controls,
and track gaps behave as expected. Session 06 was not started.
