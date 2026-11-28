# Session 08.1 - Geographic Enrichment Fix

## Summary

This session fixed the Analyzer runtime dependency and Valhalla response
handling, and simplified RAG Embeddings dataset selection.

## Root causes

- The deployed Analyzer image installed `osmium==4.3.2`, but Debian 13 did not
  provide `libexpat.so.1`, so `import osmium` failed.
- Analyzer configured `shape_match=walk_or_snap` and required both `edges` and
  `matched_points` only during later processing. Incomplete or cache-copied
  provider responses could be treated inconsistently.
- The RAG Embeddings page required a separate Inspect submission.

## Changes

- Added `libexpat1` to the Analyzer runtime Dockerfile.
- Changed geographic trace matching to `shape_match=map_snap`.
- Required `matched_points` for live and cached Valhalla responses.
- Preserved unmatched observations as warnings and avoided fabricated point-to-edge
  associations.
- Removed the RAG Embeddings Inspect button.
- Dataset selection now submits the read-only status request automatically.
- Renamed Start embedding to Create vector index and added the requested English
  explanation.

## Live verification

- Analyzer `import osmium`: successful.
- `/lib/x86_64-linux-gnu/libexpat.so.1`: available.
- Live Valhalla `map_snap` sample: HTTP 200, 10 edges, 2 matched points,
  confidence 1.0.
- Returned road way IDs included `870692938` and `498065267`.
- OSM tags:
  - `870692938`: `highway=service`
  - `498065267`: `highway=service`, `surface=asphalt`
- No road name, road reference, or explicit `maxspeed` was present in the
  tested way records.
- Live settlement lookup at `51.1694,71.4491` found `Астана`, city, approximately
  4756.7 m away.
- No explicit speed limit was available for the live representative road sample.

## Tests

- Analyzer geographic focused suite: 11 passed.
- RAG document-limit and UI focused suite: 10 passed.
- Complete Analyzer suite: 63 passed.
- Complete RAG suite: 94 passed.

## Baseline preservation

Before and after deployment:

- FINAL_ENV revision: 1.
- Active analysis run:
  `0d107e1d-d16a-460b-b980-fb295223b8f0`.
- Published corpus:
  `5ab75257-5117-5f87-8809-0469e2b0d017`.
- Corpus checksum:
  `1820cbde6eced799d7a4565dfb71ee2f66eebad18493ab3946bc29199c267de1`.
- Document count: 1040.
- READY embedding index:
  `29a18c27-58c1-552b-ad06-42f224ed3e2a`.
- Vector count: 1040.
- Existing embedding run history remains unchanged.

No FINAL_ENV documents, embeddings, datasets, or cache entries were regenerated.

## Deployment

Only the Analyzer and RAG services were rebuilt and recreated. Core, Generator,
PostgreSQL, and Valhalla remained running. All six Compose services are healthy.
The active-job check found no PENDING, RUNNING, or CANCELLING jobs.

## Remaining limitations

- A complete new analysis was not run, so full-dataset geographic or
  possible-speeding coverage is not claimed.
- The live representative response has no explicit road name, reference, or
  speed-limit tags.
- Geographic enrichment remains limited to the existing local OSM PBF and way-tag
  index.

## Manual new-analysis procedure

In the Analyzer UI, select FINAL_ENV and start a new analysis only after review.
The owner must select a new published corpus intentionally; this session does
not publish or replace any analysis result.
